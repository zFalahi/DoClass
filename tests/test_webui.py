"""Web dashboard: security checks, scan flow and report access."""

from __future__ import annotations

import http.client
import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from docclass.webui import AppState, Job, make_server

from .conftest import tree_fingerprint


@pytest.fixture()
def dashboard(settings, policy):
    opened: list[Path] = []
    state = AppState(lambda: settings, lambda: policy, folder_picker=lambda: "C:\\picked", opener=opened.append)
    server = make_server(state, port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    port = server.server_address[1]

    def request(method, path, body=None, *, token=True, host=None, origin=None, raw_token=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"Host": host or f"127.0.0.1:{port}"}
        if token:
            headers["X-DocClass-Token"] = raw_token if raw_token is not None else state.token
        if origin:
            headers["Origin"] = origin
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        ctype = resp.getheader("Content-Type", "")
        parsed = json.loads(payload) if ctype.startswith("application/json") else payload.decode("utf-8", "replace")
        return resp.status, parsed, dict(resp.getheaders())

    yield request, state, opened, port
    server.shutdown()
    server.server_close()


@pytest.fixture()
def small_folder(tmp_path, samples_dir):
    folder = tmp_path / "input"
    folder.mkdir()
    for name in ["press_release_product_launch.docx", "TOP_SECRET_passwords.txt", "vendor_newsletter_november.txt", "legacy_notes.txt"]:
        shutil.copy2(samples_dir / name, folder / name)
    return folder


def wait_for_job(request, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, data, _ = request("GET", "/api/job")
        if data["job"] and data["job"]["state"] in {"done", "failed"}:
            return data["job"]
        time.sleep(0.1)
    raise AssertionError("scan did not finish")


def test_page_is_served_with_token_and_strict_headers(dashboard):
    request, state, _, _ = dashboard
    status, html, headers = request("GET", "/", token=False)
    assert status == 200 and state.token in html
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Frame-Options"] == "DENY" and headers["X-Content-Type-Options"] == "nosniff"
    status, _, headers = request("GET", "/static/app.js", token=False)
    assert status == 200 and headers["Content-Type"].startswith("text/javascript")
    assert request("GET", "/static/../server.py", token=False)[0] == 404


def test_api_requires_token_local_host_and_same_origin(dashboard):
    request, _, _, port = dashboard
    assert request("GET", "/api/status", token=False)[0] == 403
    assert request("GET", "/api/status", raw_token="wrong")[0] == 403
    assert request("GET", "/api/status", host=f"evil.example:{port}")[0] == 421    # DNS rebinding
    assert request("GET", "/", token=False, host="evil.example")[0] == 421         # page (and token) not leaked
    assert request("POST", "/api/scan", {"folder": "x"}, origin="https://evil.example")[0] == 403
    assert request("GET", "/api/status", host=f"localhost:{port}")[0] == 200


def test_status_lists_providers_and_policy(dashboard, policy):
    request, *_ = dashboard
    status, data, _ = request("GET", "/api/status")
    assert status == 200
    names = {p["name"]: p for p in data["providers"]}
    assert names["anthropic"]["external"] is True and names["mock"]["mock"] is True
    assert [lv["name"] for lv in data["policy"]["levels"]] == policy.level_names


def test_scan_in_test_mode_end_to_end(dashboard, small_folder, settings):
    request, *_ = dashboard
    before = tree_fingerprint(small_folder)
    status, job, _ = request("POST", "/api/scan", {"folder": str(small_folder), "provider": "mock", "review": True})
    assert status == 202 and job["mock"] is True
    job = wait_for_job(request)
    assert job["state"] == "done", job["message"]
    assert job["done"] == job["total"] == 4 and len(job["records"]) == 4

    _, runs, _ = request("GET", "/api/runs")
    assert runs["runs"][0]["name"] == job["run_name"]
    _, report, _ = request("GET", f"/api/runs/{job['run_name']}")
    assert len(report["documents"]) == 4
    legacy = next(d for d in report["documents"] if d["filename"] == "legacy_notes.txt")
    assert legacy["classification"] == "RESTRICTED"

    everything = json.dumps([job, runs, report])
    assert "BEGIN RSA PRIVATE" not in everything and "123-45-6789" not in everything
    assert tree_fingerprint(small_folder) == before                       # originals untouched
    assert (settings.output_dir / job["run_name"] / "classification_results.csv").is_file()

    # Second opinion requested; a test-mode scan is reviewed in test mode (no real model).
    assert job["review"] is True and job["reviewer_model"] == job["model_id"]
    reviewed = [d for d in report["documents"] if d["reviewer_result"]]
    assert reviewed and all(d["reviewer_result"]["outcome"] in {"confirmed", "raised", "higher_kept", "not_reviewed"} for d in reviewed)


def test_scan_without_second_opinion(dashboard, small_folder):
    request, *_ = dashboard
    status, job, _ = request("POST", "/api/scan", {"folder": str(small_folder), "provider": "mock", "review": False})
    assert status == 202 and job["review"] is False
    job = wait_for_job(request)
    _, report, _ = request("GET", f"/api/runs/{job['run_name']}")
    assert job["state"] == "done" and not any(d["reviewer_result"] for d in report["documents"])


def test_external_provider_needs_consent(dashboard, small_folder):
    request, *_ = dashboard
    status, data, _ = request("POST", "/api/scan", {"folder": str(small_folder), "provider": "anthropic"})
    assert status == 403 and "consent" in data["error"]


def test_scan_input_validation(dashboard, settings, small_folder):
    request, state, _, _ = dashboard
    assert request("POST", "/api/scan", {"folder": ""})[0] == 400
    assert request("POST", "/api/scan", {"folder": str(small_folder / "missing")})[0] == 400
    assert request("POST", "/api/scan", {"folder": str(small_folder), "provider": "nope"})[0] == 400
    # output folder would land inside the input folder
    status, data, _ = request("POST", "/api/scan", {"folder": str(settings.output_dir.parent), "provider": "mock"})
    assert status == 400
    state.job = Job(job_id="x", folder="f", provider="mock", model_id="m", external=False, mock=True, recursive=False, state="running")
    assert request("POST", "/api/scan", {"folder": str(small_folder), "provider": "mock"})[0] == 409


def test_report_paths_are_confined_to_output_folder(dashboard, small_folder, tmp_path):
    request, _, opened, _ = dashboard
    request("POST", "/api/scan", {"folder": str(small_folder), "provider": "mock"})
    job = wait_for_job(request)
    assert request("GET", "/api/runs/..")[0] in {400, 404}
    assert request("GET", "/api/runs/%2E%2E%5Cinput")[0] in {400, 404}
    assert request("GET", "/api/runs/run_does_not_exist")[0] == 404
    assert request("POST", f"/api/runs/{job['run_name']}/open", {"file": "../../secret"})[0] == 400
    assert request("POST", f"/api/runs/{job['run_name']}/open", {"file": "csv"})[0] == 200
    assert opened and opened[0].name == "classification_results.csv" and opened[0].parent.name == job["run_name"]


def test_folder_picker_and_unknown_routes(dashboard):
    request, *_ = dashboard
    assert request("POST", "/api/pick-folder")[1] == {"folder": "C:\\picked"}
    assert request("GET", "/api/nothing")[0] == 404
    assert request("POST", "/", token=False)[0] == 405
