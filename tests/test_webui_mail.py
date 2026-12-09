"""Email page of the dashboard: setup state, sign-in, automatic classification on/off,
the attachment list, consent for external models, and resuming after a restart."""

from __future__ import annotations

import http.client
import json
import threading
import time
from dataclasses import replace

import pytest

from docclass import gmail as gm
from docclass.webui import AppState, make_server
from docclass.webui.mail import MailService
from docclass.webui.server import ApiError

from .test_gmail import MAIL_1, QUOTES, FakeGoogle


@pytest.fixture()
def mail_env(settings, policy, tmp_path):
    client = tmp_path / "cfg" / "client.json"
    g = replace(settings.gmail, credentials_file=client, token_file=tmp_path / "cfg" / "token.json",
                download_dir=tmp_path / "mail", poll_seconds=10)
    s = replace(settings, gmail=g)
    fake = FakeGoogle([MAIL_1], {"a1": QUOTES})
    opened: list[str] = []

    def fake_connect(settings_, open_browser, announce):
        open_browser("https://accounts.google.com/o/oauth2/v2/auth?state=test")
        settings_.gmail.token_file.parent.mkdir(parents=True, exist_ok=True)
        settings_.gmail.token_file.write_text(json.dumps({"refresh_token": "r", "account": "inbox@example.com"}))
        return "inbox@example.com"

    def client_factory(settings_):
        store = gm.TokenStore(settings_.gmail.token_file, gm.load_client_config(settings_.gmail.credentials_file), fake)
        return gm.GmailClient(store, fake)

    def fake_disconnect(settings_):   # the real one also revokes the token at Google
        existed = settings_.gmail.token_file.exists()
        settings_.gmail.token_file.unlink(missing_ok=True)
        return existed

    def make_mail():
        return MailService(lambda: s, lambda: policy, api_error=ApiError, prefs_path=tmp_path / "cfg" / "watch.json",
                           connect_fn=fake_connect, open_browser=opened.append, client_factory=client_factory,
                           disconnect_fn=fake_disconnect)

    mail = make_mail()
    state = AppState(lambda: s, lambda: policy, mail_service=mail)
    server = make_server(state, port=0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    port = server.server_address[1]

    def request(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"Host": f"127.0.0.1:{port}", "X-DocClass-Token": state.token}
        data = json.dumps(body).encode() if body is not None else None
        if data:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = json.loads(resp.read())
        conn.close()
        return resp.status, payload

    yield {"request": request, "settings": s, "mail": mail, "make_mail": make_mail, "client": client, "opened": opened}
    mail.stop_watch(remember=False)
    server.shutdown()
    server.server_close()


def add_client_file(env):
    env["client"].parent.mkdir(parents=True, exist_ok=True)
    env["client"].write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "cs"}}))


def wait_until(fn, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("condition not reached")


def test_status_explains_setup_before_the_client_file_exists(mail_env):
    code, s = mail_env["request"]("GET", "/api/gmail/status")
    assert code == 200 and not s["client_file_found"] and not s["connected"] and s["recent"] == []
    code, err = mail_env["request"]("POST", "/api/gmail/connect")
    assert code == 400 and "not found" in err["error"]


def test_connect_opens_google_sign_in_and_reports_the_account(mail_env):
    add_client_file(mail_env)
    code, r = mail_env["request"]("POST", "/api/gmail/connect")
    assert code == 202 and r["url"].startswith("https://accounts.google.com/")
    assert mail_env["opened"] and mail_env["opened"][0] == r["url"]           # opened in the system browser
    s = wait_until(lambda: (lambda st: st if st["connected"] else None)(mail_env["request"]("GET", "/api/gmail/status")[1]))
    assert s["account"] == "inbox@example.com" and s["connect"]["state"] == "done"


def test_automatic_classification_lists_new_attachments(mail_env):
    add_client_file(mail_env)
    req = mail_env["request"]
    req("POST", "/api/gmail/connect")
    wait_until(lambda: req("GET", "/api/gmail/status")[1]["connected"])
    code, r = req("POST", "/api/gmail/watch", {"enabled": True, "provider": "mock"})
    assert code == 200 and r["watch"]["running"] and r["watch"]["provider"] == "mock"
    s = wait_until(lambda: (lambda st: st if st["recent"] else None)(req("GET", "/api/gmail/status")[1]))
    names = {a["filename"] for a in s["recent"]}
    assert "quotes.txt" in names
    item = next(a for a in s["recent"] if a["filename"] == "quotes.txt")
    assert item["from"] == "finance@acme.example" and item["run"].startswith("gmail_")
    # The attachment's full report opens like any other run, with the email details on it.
    code, run = req("GET", f"/api/runs/{item['run']}")
    doc = next(d for d in run["documents"] if d["document_id"] == item["document_id"])
    assert code == 200 and doc["source"]["subject"].startswith("Q3")
    assert req("GET", "/api/gmail/status")[1]["auto_watch"] is True

    code, r = req("POST", "/api/gmail/watch", {"enabled": False})
    assert code == 200 and not r["watch"]["running"]
    assert req("GET", "/api/gmail/status")[1]["auto_watch"] is False


def test_external_model_needs_consent(mail_env):
    add_client_file(mail_env)
    req = mail_env["request"]
    req("POST", "/api/gmail/connect")
    wait_until(lambda: req("GET", "/api/gmail/status")[1]["connected"])
    code, err = req("POST", "/api/gmail/watch", {"enabled": True, "provider": "anthropic"})
    assert code == 403 and "consent" in err["error"]
    assert not req("GET", "/api/gmail/status")[1]["watch"]["running"]


def test_watching_resumes_after_a_restart_and_stops_on_disconnect(mail_env):
    add_client_file(mail_env)
    req = mail_env["request"]
    req("POST", "/api/gmail/connect")
    wait_until(lambda: req("GET", "/api/gmail/status")[1]["connected"])
    req("POST", "/api/gmail/watch", {"enabled": True, "provider": "mock"})
    mail_env["mail"].stop_watch(remember=False)                 # the dashboard closes; the choice stays saved

    restarted = mail_env["make_mail"]()
    restarted.autostart()
    try:
        assert restarted.status()["watch"]["running"]
        assert restarted.disconnect()["disconnected"]
        st = restarted.status()
        assert not st["connected"] and not st["watch"]["running"] and not st["auto_watch"]
        assert not mail_env["settings"].gmail.token_file.exists()
    finally:
        restarted.stop_watch(remember=False)


def test_check_now_needs_the_watcher(mail_env):
    code, err = mail_env["request"]("POST", "/api/gmail/check")
    assert code == 409 and "off" in err["error"]
