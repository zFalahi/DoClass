"""Gmail connector against a simulated Google: sign-in, token refresh, message parsing,
safe attachment saving, classification with email details, de-duplication."""

from __future__ import annotations

import base64
import csv
import io
import json
import threading
import urllib.parse
import urllib.request
from dataclasses import replace

import pytest

from docclass import gmail as gm
from docclass.providers import MockProvider

from .conftest import llm_json


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def header(name, value):
    return {"name": name, "value": value}


def message(mid, ms, sender, subject, parts):
    return {"id": mid, "internalDate": str(ms), "payload": {
        "mimeType": "multipart/mixed", "headers": [header("From", sender), header("Subject", subject)], "parts": parts}}


TEXT_BODY = {"mimeType": "text/plain", "filename": "", "body": {"size": 5, "data": b64(b"Hello")}}
INLINE_LOGO = {"mimeType": "image/png", "filename": "logo.png", "headers": [header("Content-Disposition", "inline; filename=logo.png")],
               "body": {"size": 10, "attachmentId": "logo"}}
QUOTES = b"Supplier quotes for 2027: Gulf Mills AED 1,640 per tonne, Emirates Grain AED 1,595.\n"


class FakeGoogle:
    """Answers the few Google endpoints the connector uses."""

    def __init__(self, messages, attachments):
        self.messages = {m["id"]: m for m in messages}
        self.attachments = attachments
        self.refresh_ok = True
        self.calls = []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append((req.get_method(), url))
        if url.startswith(gm.TOKEN_URI):
            form = dict(urllib.parse.parse_qsl(req.data.decode()))
            if form["grant_type"] == "refresh_token" and not self.refresh_ok:
                raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b'{"error": "invalid_grant"}'))
            return self._json({"access_token": "access-1", "expires_in": 3600, "refresh_token": "refresh-1", "scope": gm.SCOPE})
        assert req.get_header("Authorization", "").startswith("Bearer ")
        path = urllib.parse.urlparse(url).path.split("/users/me/")[1]
        if path == "profile":
            return self._json({"emailAddress": "inbox@example.com"})
        if path == "messages":
            return self._json({"messages": [{"id": i} for i in reversed(list(self.messages))]})
        parts = path.split("/")
        if len(parts) == 2:
            return self._json(self.messages[parts[1]])
        return self._json({"data": b64(self.attachments[parts[3]])})

    @staticmethod
    def _json(obj):
        return io.BytesIO(json.dumps(obj).encode())


@pytest.fixture()
def gsettings(settings, tmp_path):
    client = tmp_path / "secret" / "client.json"
    client.parent.mkdir()
    client.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "csecret"}}))
    g = replace(settings.gmail, credentials_file=client, token_file=tmp_path / "secret" / "token.json",
                download_dir=tmp_path / "mail")
    return replace(settings, gmail=g)


def connected_client(gsettings, fake):
    store = gm.TokenStore(gsettings.gmail.token_file, gm.load_client_config(gsettings.gmail.credentials_file), fake)
    store.save(refresh_token="refresh-1")
    return gm.GmailClient(store, fake)


MAIL_1 = message("m1", 1_800_000_000_000, "Finance <finance@acme.example>", "Q3 \x1b[31mquotes",
                 [TEXT_BODY, INLINE_LOGO,
                  {"mimeType": "text/plain", "filename": "quotes.txt", "body": {"size": len(QUOTES), "attachmentId": "a1"}},
                  {"mimeType": "multipart/related", "filename": "", "body": {"size": 0}, "parts": [
                      {"mimeType": "text/plain", "filename": "../../evil.txt", "body": {"size": 4, "data": b64(b"note")}}]}])
MAIL_2 = message("m2", 1_800_000_060_000, "Bob <bob@example.org>", "No files here", [TEXT_BODY])


def test_parse_message_finds_attachments_and_skips_inline_images():
    item = gm.parse_message(MAIL_1)
    assert item.sender == "finance@acme.example" and "\x1b" not in item.subject
    assert [a.filename for a in item.attachments] == ["quotes.txt", "../../evil.txt"]
    assert gm.parse_message(MAIL_2).attachments == []


def test_safe_filename_blocks_paths_devices_and_duplicates():
    used: set[str] = set()
    assert gm.safe_filename("../../evil.txt", used) == "evil.txt"
    assert gm.safe_filename("C:\\Windows\\evil.txt", used) == "evil (2).txt"
    assert gm.safe_filename("CON.txt", used) == "_CON.txt"
    assert gm.safe_filename('a<b>:"c|?*.pdf', used) == "a_b___c___.pdf"
    assert gm.safe_filename("...", used) == "attachment"
    assert gm.safe_filename("تقرير.pdf", used) == "تقرير.pdf"


def test_watcher_classifies_new_attachments_and_records_the_email(gsettings, policy):
    fake = FakeGoogle([MAIL_1, MAIL_2], {"a1": QUOTES})
    provider = MockProvider(responses={"quotes.txt": llm_json(classification="CONFIDENTIAL", policy_criteria=["CON-2"])})
    watcher = gm.GmailWatcher(gsettings, policy, provider, connected_client(gsettings, fake), account="inbox@example.com",
                              clock=lambda: 1_799_999_000, sleep=lambda _: None)
    watcher.start()
    result = watcher.poll_once()

    assert [m.message_id for m in result.emails] == ["m1"]            # m2 has no attachments
    docs = {d.filename: d for d in result.run.report.documents}
    assert set(docs) == {"quotes.txt", "evil.txt"}                     # logo skipped, name sanitised
    assert docs["quotes.txt"].classification == "CONFIDENTIAL"
    src = docs["quotes.txt"].source
    assert src["from"] == "finance@acme.example" and src["message_id"] == "m1" and src["account"] == "inbox@example.com"
    assert result.run.report.source["type"] == "gmail"
    # Saved only inside the download folder, one folder per email; reports outside it.
    saved = [p for p in gsettings.gmail.download_dir.rglob("*") if p.is_file() and p.name != ".gmail_state.json"]
    assert len(saved) == 2 and all(gsettings.gmail.download_dir in p.parents for p in saved)
    assert result.run.output_dir.parent == gsettings.output_dir
    rows = list(csv.DictReader(result.run.csv_path.open(encoding="utf-8-sig")))
    assert any(r["Source"].startswith("Email from finance@acme.example") for r in rows)
    # Read-only: only GET requests to Gmail.
    assert all(method == "GET" for method, url in fake.calls if "gmail.googleapis.com" in url)


def test_handled_mail_is_not_classified_twice(gsettings, policy):
    fake = FakeGoogle([MAIL_1], {"a1": QUOTES})
    watcher = gm.GmailWatcher(gsettings, policy, MockProvider(), connected_client(gsettings, fake), sleep=lambda _: None)
    watcher.start()
    assert watcher.poll_once().run is not None
    again = gm.GmailWatcher(gsettings, policy, MockProvider(), connected_client(gsettings, fake), sleep=lambda _: None)
    assert again.poll_once().run is None                                 # state survives a restart


def test_attachments_can_be_deleted_after_classification(gsettings, policy):
    s = replace(gsettings, gmail=replace(gsettings.gmail, keep_attachments=False))
    fake = FakeGoogle([MAIL_1], {"a1": QUOTES})
    watcher = gm.GmailWatcher(s, policy, MockProvider(), connected_client(s, fake), sleep=lambda _: None)
    watcher.start()
    assert watcher.poll_once().run.report.documents
    assert not [p for p in s.gmail.download_dir.rglob("*") if p.is_file() and p.name != ".gmail_state.json"]


def test_expired_sign_in_asks_to_reconnect(gsettings):
    fake = FakeGoogle([], {})
    fake.refresh_ok = False
    with pytest.raises(gm.GmailAuthError, match="connect"):
        connected_client(gsettings, fake).profile()


def test_missing_oauth_client_file_explains_setup(gsettings, tmp_path):
    with pytest.raises(gm.GmailAuthError, match="Desktop app"):
        gm.load_client_config(tmp_path / "nope.json")


def _browser(state_override=None):
    """Simulated browser: follows the sign-in link by calling the loopback redirect."""

    def open_browser(url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        assert q["scope"] == gm.SCOPE and q["code_challenge_method"] == "S256"
        redirect = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "auth-code", "state": state_override or q["state"]})
        threading.Timer(0.2, lambda: urllib.request.urlopen(redirect, timeout=5).read()).start()

    return open_browser


def test_connect_saves_a_read_only_token(gsettings):
    fake = FakeGoogle([], {})
    account = gm.connect(gsettings, open_browser=_browser(), announce=lambda _m: None, opener=fake, timeout_seconds=10)
    saved = json.loads(gsettings.gmail.token_file.read_text())
    assert account == "inbox@example.com" and saved["refresh_token"] == "refresh-1" and saved["scope"] == gm.SCOPE


def test_connect_rejects_a_forged_redirect(gsettings):
    with pytest.raises(gm.GmailAuthError, match="not completed"):
        gm.connect(gsettings, open_browser=_browser(state_override="forged"), announce=lambda _m: None,
                   opener=FakeGoogle([], {}), timeout_seconds=10)
    assert not gsettings.gmail.token_file.exists()


def test_gmail_settings_load(settings):
    assert settings.gmail.label == "INBOX" and settings.gmail.poll_seconds >= 10
    assert settings.gmail.token_file.name == "gmail_token.json"
