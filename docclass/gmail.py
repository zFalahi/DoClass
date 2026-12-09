"""Gmail connector: classify attachments of incoming email as they arrive.

* ``connect``  - one-time Google sign-in (OAuth 2.0 for installed apps, with PKCE and a
  loopback redirect on 127.0.0.1). The person signs in in their own browser; this program
  never sees the password. Only the read-only Gmail scope is requested.
* ``GmailClient`` - minimal Gmail REST client (profile, list messages, get message,
  get attachment) on the standard library; the access token is refreshed automatically.
* ``GmailWatcher`` - checks the mailbox every few seconds for new mail with attachments,
  saves each attachment in its own folder (one folder per email), classifies the batch
  with the normal pipeline and records the sender, subject and time on every result.

Nothing in the mailbox is changed. Attachments are untrusted data: they are saved under
sanitised names, never opened by anything other than the text extractors, and their
content is treated exactly like any other document's.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parseaddr
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable

from .config import Policy, Settings
from .pipeline import ClassificationPipeline, RunResult
from .providers.base import LLMProvider
from .reports import write_reports

log = logging.getLogger("docclass.gmail")

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
HTTP_TIMEOUT = 30
MAX_PROCESSED_IDS = 5000
LOOKBACK_MARGIN_SECONDS = 3600   # re-ask Gmail for the last hour each time; already-seen mail is skipped


class GmailError(Exception):
    """A Gmail or Google sign-in problem."""


class GmailAuthError(GmailError):
    """Sign-in is missing, expired or revoked: run `docclass gmail connect` again."""


class GmailTransientError(GmailError):
    """Network trouble or Google rate limit; the next check tries again."""


# ----------------------------------------------------------------- files


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_client_config(path: Path) -> dict[str, str]:
    """Read the OAuth client JSON downloaded from Google Cloud ("Desktop app" type)."""
    if not path.is_file():
        raise GmailAuthError(
            f"Google OAuth client file not found: {path}\n"
            "Create a 'Desktop app' OAuth client in Google Cloud (Gmail API enabled), download its JSON "
            "and save it there - see the README section 'Gmail attachments'."
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GmailAuthError(f"Cannot read the OAuth client file {path} ({type(exc).__name__})") from exc
    block = raw.get("installed") or raw.get("web") or raw
    if not block.get("client_id") or not block.get("client_secret"):
        raise GmailAuthError(f"{path} is not a Google OAuth client file (client_id / client_secret missing)")
    return {
        "client_id": block["client_id"],
        "client_secret": block["client_secret"],
        "auth_uri": block.get("auth_uri") or AUTH_URI,
        "token_uri": block.get("token_uri") or TOKEN_URI,
    }


Opener = Callable[..., Any]


def _http_json(opener: Opener, url: str, *, data: dict | None = None, headers: dict | None = None) -> dict:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers or {}, method="POST" if body is not None else "GET")
    try:
        with opener(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail, error_code = "", ""
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
            err = payload.get("error")
            if isinstance(err, dict):          # Gmail API errors
                detail = str(err.get("message") or "")
            else:                              # OAuth token endpoint errors
                error_code = str(err or "")
                detail = str(payload.get("error_description") or error_code)
        except Exception:  # noqa: BLE001 - the error body is optional
            pass
        suffix = f": {detail[:160]}" if detail else ""
        if exc.code == 401 or error_code in {"invalid_grant", "invalid_client", "unauthorized_client"}:
            raise GmailAuthError(f"Google rejected the sign-in ({exc.code}{suffix}). Run `docclass gmail connect` again.") from exc
        if exc.code == 403:
            raise GmailError(f"Google refused access (403{suffix}). Is the Gmail API enabled in the Google Cloud project of this OAuth client?") from exc
        if exc.code in (429, 500, 502, 503, 504):
            raise GmailTransientError(f"Google is busy ({exc.code}); trying again on the next check") from exc
        raise GmailError(f"Google request failed ({exc.code}{suffix})") from exc
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
        raise GmailTransientError(f"Cannot reach Google ({type(getattr(exc, 'reason', exc)).__name__}); trying again on the next check") from exc


# -------------------------------------------------------------- sign-in


class TokenStore:
    """The saved sign-in: refresh token + short-lived access token. Never printed or logged."""

    def __init__(self, path: Path, client: dict[str, str], opener: Opener = urllib.request.urlopen, clock: Callable[[], float] = time.time):
        self.path = path
        self.client = client
        self.opener = opener
        self.clock = clock
        self.data: dict[str, Any] = {}
        if path.is_file():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.data = {}

    @property
    def connected(self) -> bool:
        return bool(self.data.get("refresh_token"))

    @property
    def account(self) -> str | None:
        return self.data.get("account")

    def save(self, **updates) -> None:
        self.data.update(updates)
        _atomic_write_json(self.path, self.data)

    def access_token(self) -> str:
        if not self.connected:
            raise GmailAuthError("Gmail is not connected yet. Run `docclass gmail connect` first.")
        if self.data.get("access_token") and self.clock() < float(self.data.get("expires_at", 0)) - 60:
            return self.data["access_token"]
        return self.refresh()

    def refresh(self) -> str:
        tok = _http_json(self.opener, self.client["token_uri"], data={
            "grant_type": "refresh_token",
            "refresh_token": self.data["refresh_token"],
            "client_id": self.client["client_id"],
            "client_secret": self.client["client_secret"],
        })
        if not tok.get("access_token"):
            raise GmailAuthError("Google did not return an access token. Run `docclass gmail connect` again.")
        self.save(access_token=tok["access_token"], expires_at=self.clock() + int(tok.get("expires_in", 3600)))
        return tok["access_token"]


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class _CallbackHandler(BaseHTTPRequestHandler):
    """Receives Google's redirect on 127.0.0.1 once, checks `state`, keeps the code."""

    expected_state = ""
    result: dict[str, str] = {}

    def do_GET(self):  # noqa: N802 - http.server API
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
        if urllib.parse.urlparse(self.path).path not in ("/", ""):
            self.send_response(404)
            self.end_headers()
            return
        ok = query.get("state") == type(self).expected_state and "code" in query
        if ok:
            type(self).result = {"code": query["code"]}
            message = "Gmail is connected to DocClass. You can close this tab."
        else:
            type(self).result = {"error": query.get("error") or "state_mismatch"}
            message = "Sign-in was not completed. You can close this tab and try again."
        body = f"<!doctype html><meta charset='utf-8'><title>DocClass</title><p style='font:16px system-ui'>{message}</p>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):  # keep the code out of the console
        pass


def connect(settings: Settings, *, open_browser: Callable[[str], Any] = webbrowser.open, announce: Callable[[str], None] = print,
            opener: Opener = urllib.request.urlopen, timeout_seconds: int = 300) -> str:
    """Run the one-time sign-in and save the token. Returns the connected Gmail address."""
    client = load_client_config(settings.gmail.credentials_file)
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(24)
    handler = type("Handler", (_CallbackHandler,), {"expected_state": state, "result": {}})
    server = HTTPServer(("127.0.0.1", 0), handler)
    server.timeout = 1
    redirect = f"http://127.0.0.1:{server.server_address[1]}/"
    url = client["auth_uri"] + "?" + urllib.parse.urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    announce("A Google sign-in page is opening in your browser. Sign in and allow read-only Gmail access.")
    announce(f"If it does not open, paste this address into your browser:\n{url}\n")
    try:
        open_browser(url)
    except Exception:  # noqa: BLE001 - the printed link is the fallback
        pass
    deadline = time.time() + timeout_seconds
    try:
        while not handler.result and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not handler.result:
        raise GmailAuthError("Sign-in timed out. Run `docclass gmail connect` again.")
    if "code" not in handler.result:
        raise GmailAuthError(f"Sign-in was not completed ({handler.result.get('error')}).")
    tok = _http_json(opener, client["token_uri"], data={
        "grant_type": "authorization_code", "code": handler.result["code"], "redirect_uri": redirect,
        "client_id": client["client_id"], "client_secret": client["client_secret"], "code_verifier": verifier,
    })
    if not tok.get("refresh_token"):
        raise GmailAuthError("Google did not return a refresh token. Remove DocClass under https://myaccount.google.com/permissions and connect again.")
    granted = set(str(tok.get("scope", SCOPE)).split())
    if SCOPE not in granted:
        raise GmailAuthError("Read-only Gmail access was not granted. Connect again and tick the Gmail permission.")
    store = TokenStore(settings.gmail.token_file, client, opener)
    store.data = {}
    store.save(refresh_token=tok["refresh_token"], access_token=tok.get("access_token"),
               expires_at=time.time() + int(tok.get("expires_in", 3600)), scope=SCOPE, connected_at=_now_iso())
    account = GmailClient(store, opener).profile().get("emailAddress", "")
    store.save(account=account)
    return account


def disconnect(settings: Settings, opener: Opener = urllib.request.urlopen) -> bool:
    """Revoke the sign-in at Google (best effort) and delete the saved token."""
    path = settings.gmail.token_file
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        token = data.get("refresh_token") or data.get("access_token")
        if token:
            _http_json(opener, REVOKE_URI, data={"token": token})
    except (GmailError, OSError, json.JSONDecodeError):
        pass  # deleting the local token is what matters
    path.unlink(missing_ok=True)
    return True


# --------------------------------------------------------------- client


class GmailClient:
    def __init__(self, tokens: TokenStore, opener: Opener = urllib.request.urlopen):
        self.tokens = tokens
        self.opener = opener

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = f"{API}/{path}" + (("?" + urllib.parse.urlencode(params, doseq=True)) if params else "")
        try:
            return _http_json(self.opener, url, headers={"Authorization": f"Bearer {self.tokens.access_token()}"})
        except GmailAuthError:
            # The access token may have been revoked early: refresh once, then give up.
            self.tokens.data.pop("access_token", None)
            return _http_json(self.opener, url, headers={"Authorization": f"Bearer {self.tokens.refresh()}"})

    def profile(self) -> dict:
        return self._get("profile")

    def list_message_ids(self, query: str, label: str | None, limit: int = 500) -> list[str]:
        ids: list[str] = []
        page = None
        while len(ids) < limit:
            params: dict[str, Any] = {"q": query, "maxResults": min(100, limit - len(ids))}
            if label:
                params["labelIds"] = label
            if page:
                params["pageToken"] = page
            data = self._get("messages", params)
            ids += [m["id"] for m in data.get("messages", [])]
            page = data.get("nextPageToken")
            if not page:
                break
        return ids

    def get_message(self, message_id: str) -> dict:
        return self._get(f"messages/{urllib.parse.quote(message_id)}", {"format": "full"})

    def get_attachment(self, message_id: str, attachment_id: str) -> bytes:
        data = self._get(f"messages/{urllib.parse.quote(message_id)}/attachments/{urllib.parse.quote(attachment_id)}")
        return _b64(data.get("data", ""))


def _b64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)) if data else b""


# -------------------------------------------------------- email parsing


@dataclass
class MailAttachment:
    filename: str
    mime_type: str
    size: int
    attachment_id: str | None = None
    inline_data: str | None = None


@dataclass
class MailItem:
    message_id: str
    sender: str
    subject: str
    received_at: str
    internal_ms: int
    attachments: list[MailAttachment] = field(default_factory=list)


def parse_message(msg: dict) -> MailItem:
    """Pull sender, subject, time and the attachment parts out of a Gmail `format=full` message.
    Inline images (signature logos, pasted pictures) are skipped; every other part that has
    a filename counts as an attachment."""
    payload = msg.get("payload") or {}
    headers = {h.get("name", "").lower(): h.get("value", "") for h in payload.get("headers", [])}
    internal_ms = int(msg.get("internalDate") or 0)
    received = datetime.fromtimestamp(internal_ms / 1000, tz=timezone.utc).astimezone().isoformat(timespec="seconds") if internal_ms else ""
    def clean(text: str) -> str:  # headers are attacker-controlled: no control characters
        return re.sub(r"[\x00-\x1f\x7f\s]+", " ", text).strip()

    item = MailItem(
        message_id=msg.get("id", ""),
        sender=clean(parseaddr(headers.get("from", ""))[1] or headers.get("from", ""))[:200],
        subject=clean(headers.get("subject", ""))[:300],
        received_at=received,
        internal_ms=internal_ms,
    )

    def walk(part: dict) -> None:
        for child in part.get("parts", []) or []:
            walk(child)
        name = (part.get("filename") or "").strip()
        body = part.get("body") or {}
        if not name or not (body.get("attachmentId") or body.get("data")):
            return
        part_headers = {h.get("name", "").lower(): h.get("value", "").lower() for h in part.get("headers", [])}
        mime = (part.get("mimeType") or "").lower()
        if mime.startswith("image/") and part_headers.get("content-disposition", "").startswith("inline"):
            return
        item.attachments.append(MailAttachment(name, mime, int(body.get("size") or 0), body.get("attachmentId"), body.get("data")))

    walk(payload)
    return item


_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_filename(name: str, used: set[str]) -> str:
    """A file name that is safe on Windows and Linux: no folders, control or reserved
    characters, no reserved device names, not too long, and unique within its folder."""
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .") or "attachment"
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if stem.lower() in _RESERVED:
        stem = "_" + stem
    stem = stem[:120]
    ext = ext[:16]
    candidate = f"{stem}.{ext}" if ext else stem
    n = 2
    while candidate.lower() in used:
        candidate = f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})"
        n += 1
    used.add(candidate.lower())
    return candidate


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------- watcher


@dataclass
class PollResult:
    emails: list[MailItem]
    run: RunResult | None


class GmailWatcher:
    """Find new mail with attachments, save the attachments, classify them, report."""

    def __init__(self, settings: Settings, policy: Policy, provider: LLMProvider, client: GmailClient, *,
                 state_path: Path | None = None, account: str | None = None,
                 after_review: Callable[[Path], None] | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self.cfg = settings.gmail
        self.client = client
        self.account = account
        self.after_review = after_review
        self.clock = clock
        self.sleep = sleep
        self.pipeline = ClassificationPipeline(settings, policy, provider, sleep=sleep)
        self.state_path = state_path or (self.cfg.download_dir / ".gmail_state.json")
        self.state: dict[str, Any] = {}
        if self.state_path.is_file():
            try:
                self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.state = {}

    # ---- state
    def start(self, backfill_minutes: int = 0) -> None:
        """First run: only mail from now on (or the last N minutes) is classified."""
        if "after_epoch" not in self.state or backfill_minutes:
            self.state["after_epoch"] = int(self.clock()) - max(0, backfill_minutes) * 60
            self.state.setdefault("processed", [])
            self._save_state()

    def _save_state(self) -> None:
        self.state["processed"] = self.state.get("processed", [])[-MAX_PROCESSED_IDS:]
        _atomic_write_json(self.state_path, self.state)

    # ---- one check
    def poll_once(self) -> PollResult:
        if "after_epoch" not in self.state:
            self.start()
        after = int(self.state["after_epoch"])
        query = f"{self.cfg.query} after:{after}".strip()
        seen = set(self.state.get("processed", []))
        new_ids = [i for i in self.client.list_message_ids(query, self.cfg.label or None) if i not in seen]
        if not new_ids:
            self.state["last_check"] = _now_iso()
            self._save_state()
            return PollResult([], None)

        emails = sorted((parse_message(self.client.get_message(i)) for i in new_ids), key=lambda m: m.internal_ms)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        batch = self.cfg.download_dir / f"gmail_{stamp}_{secrets.token_hex(2)}"
        sources: dict[tuple[str, ...], dict] = {}
        with_files = []
        for mail in emails:
            if not mail.attachments:
                continue
            when = datetime.fromtimestamp(mail.internal_ms / 1000).strftime("%Y%m%d_%H%M%S") if mail.internal_ms else stamp
            folder = batch / f"{when}_{re.sub(r'[^A-Za-z0-9]', '', mail.message_id)[:12]}"
            folder.mkdir(parents=True, exist_ok=True)
            used: set[str] = set()
            for att in mail.attachments:
                data = _b64(att.inline_data) if att.inline_data else self.client.get_attachment(mail.message_id, att.attachment_id or "")
                path = folder / safe_filename(att.filename, used)
                with open(path, "xb") as fh:   # never overwrite anything
                    fh.write(data)
                sources[path.relative_to(batch).parts] = {
                    "type": "email", "from": mail.sender, "subject": mail.subject, "received_at": mail.received_at,
                    "message_id": mail.message_id, "attachment_name": att.filename, "account": self.account,
                }
            with_files.append(mail)

        run = None
        if with_files:
            run = self.pipeline.run(batch, output_dir=self.settings.output_dir / batch.name, recursive=True)
            for rec in run.report.documents:
                rec.source = sources.get(Path(rec.relative_path).parts)
            run.report.source = {"type": "gmail", "account": self.account, "emails": len(with_files),
                                 "label": self.cfg.label, "query": self.cfg.query}
            write_reports(run.report, run.output_dir)
            if self.after_review:
                self.after_review(run.json_path)
            if not self.cfg.keep_attachments:
                shutil.rmtree(batch, ignore_errors=True)

        # Remember what was handled, and move the search window forward (with a margin).
        self.state["processed"] = self.state.get("processed", []) + new_ids
        newest = max((m.internal_ms for m in emails), default=0) // 1000
        if newest:
            self.state["after_epoch"] = max(after, newest - LOOKBACK_MARGIN_SECONDS)
        self.state["last_check"] = _now_iso()
        self._save_state()
        return PollResult(with_files, run)

    # ---- loop
    def run_forever(self, on_result: Callable[[PollResult], None], on_error: Callable[[Exception], None],
                    stop: Callable[[], bool] = lambda: False) -> None:
        delay = self.cfg.poll_seconds
        while not stop():
            try:
                result = self.poll_once()
                on_result(result)
                delay = self.cfg.poll_seconds
            except GmailAuthError:
                raise
            except GmailTransientError as exc:
                on_error(exc)
                delay = min(delay * 2, 600)   # back off while Google or the network is unavailable
            self.sleep(delay)
