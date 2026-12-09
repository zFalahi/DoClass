"""Email page of the dashboard: Gmail connection and the automatic attachment watcher.

The watcher runs in a background thread of the dashboard server, so new attachments are
classified while the dashboard is open, and it is switched back on automatically the
next time the dashboard starts (the choice is saved in the per-user DocClass folder).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import webbrowser
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable

from .. import gmail as gm
from ..config import ConfigError, Policy, Settings, user_config_dir
from ..providers import ExternalProcessingNotAllowed, ProviderError, create_provider

log = logging.getLogger("docclass.webui.mail")

RECENT_RUNS = 30        # gmail_* report folders read for the activity list
RECENT_ATTACHMENTS = 50


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class MailService:
    def __init__(self, settings_loader: Callable[[], Settings], policy_loader: Callable[[], Policy], *,
                 api_error: type[Exception], prefs_path: Path | None = None,
                 connect_fn: Callable[..., str] = gm.connect, open_browser: Callable[[str], Any] = webbrowser.open,
                 client_factory: Callable[[Settings], gm.GmailClient] | None = None,
                 disconnect_fn: Callable[[Settings], bool] = gm.disconnect):
        self.settings_loader = settings_loader
        self.policy_loader = policy_loader
        self.ApiError = api_error
        self.prefs_path = prefs_path or (user_config_dir() / "gmail_watch.json")
        self.connect_fn = connect_fn
        self.open_browser = open_browser
        self.client_factory = client_factory or self._default_client
        self.disconnect_fn = disconnect_fn
        self.lock = threading.Lock()
        # sign-in
        self.connect_state = "idle"            # idle | waiting | done | failed
        self.connect_url: str | None = None
        self.connect_error: str | None = None
        # watcher
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.watch: dict[str, Any] = {"running": False}

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _default_client(settings: Settings) -> gm.GmailClient:
        store = gm.TokenStore(settings.gmail.token_file, gm.load_client_config(settings.gmail.credentials_file))
        return gm.GmailClient(store)

    def _prefs(self) -> dict[str, Any]:
        try:
            return json.loads(self.prefs_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_prefs(self, **updates) -> None:
        data = self._prefs() | updates
        self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.prefs_path.with_name(self.prefs_path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.prefs_path)

    def _account(self, settings: Settings) -> tuple[bool, str | None]:
        path = settings.gmail.token_file
        if not path.is_file():
            return False, None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False, None
        return bool(data.get("refresh_token")), data.get("account")

    # ------------------------------------------------------------- status

    def status(self) -> dict[str, Any]:
        settings = self.settings_loader()
        g = settings.gmail
        connected, account = self._account(settings)
        state_file = g.download_dir / ".gmail_state.json"
        try:
            watch_state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
        except (OSError, ValueError):
            watch_state = {}
        prefs = self._prefs()
        with self.lock:
            watch = dict(self.watch)
            connect = {"state": self.connect_state, "url": self.connect_url, "error": self.connect_error}
        return {
            "client_file": str(g.credentials_file),
            "client_file_found": g.credentials_file.is_file(),
            "token_file": str(g.token_file),
            "connected": connected,
            "account": account,
            "connect": connect,
            "label": g.label,
            "query": g.query,
            "poll_seconds": g.poll_seconds,
            "download_dir": str(g.download_dir),
            "keep_attachments": g.keep_attachments,
            "auto_watch": bool(prefs.get("enabled")),
            "preferred_provider": prefs.get("provider"),
            "watch": watch,
            "last_check": watch_state.get("last_check"),
            "emails_handled": len(watch_state.get("processed", [])),
            "recent": self.recent_attachments(settings),
        }

    def recent_attachments(self, settings: Settings) -> list[dict[str, Any]]:
        base = settings.output_dir
        if not base.is_dir():
            return []
        runs = sorted((d for d in base.iterdir() if d.is_dir() and d.name.startswith("gmail_")), key=lambda d: d.name, reverse=True)
        items: list[dict[str, Any]] = []
        for run in runs[:RECENT_RUNS]:
            try:
                data = json.loads((run / "classification_results.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for d in data.get("documents", []):
                src = d.get("source") or {}
                if src.get("type") != "email":
                    continue
                items.append({
                    "run": run.name, "document_id": d.get("document_id"), "filename": d.get("filename"),
                    "classification": d.get("classification"), "confidence": d.get("confidence"),
                    "review_level": (d.get("review") or {}).get("level"), "from": src.get("from"),
                    "subject": src.get("subject"), "received_at": src.get("received_at"),
                })
        items.sort(key=lambda x: x.get("received_at") or "", reverse=True)
        return items[:RECENT_ATTACHMENTS]

    # ------------------------------------------------------------ sign-in

    def start_connect(self) -> dict[str, Any]:
        settings = self.settings_loader()
        if not settings.gmail.credentials_file.is_file():
            raise self.ApiError(HTTPStatus.BAD_REQUEST, f"Google OAuth client file not found: {settings.gmail.credentials_file}. Follow the setup steps on this page first.")
        with self.lock:
            if self.connect_state == "waiting":
                return {"state": "waiting", "url": self.connect_url}
            self.connect_state, self.connect_url, self.connect_error = "waiting", None, None
        url_ready = threading.Event()

        def opener(url: str) -> None:
            with self.lock:
                self.connect_url = url
            url_ready.set()
            try:
                self.open_browser(url)
            except Exception:  # noqa: BLE001 - the page shows the link as a fallback
                pass

        def run() -> None:
            try:
                account = self.connect_fn(settings, open_browser=opener, announce=lambda _m: None)
                with self.lock:
                    self.connect_state, self.connect_error = "done", None
                log.info("Gmail connected: %s", account)
            except gm.GmailError as exc:
                with self.lock:
                    self.connect_state, self.connect_error = "failed", str(exc).splitlines()[0][:300]
            except Exception as exc:  # noqa: BLE001
                with self.lock:
                    self.connect_state, self.connect_error = "failed", f"Sign-in failed ({type(exc).__name__})"
            finally:
                url_ready.set()

        threading.Thread(target=run, name="gmail-connect", daemon=True).start()
        url_ready.wait(10)
        with self.lock:
            return {"state": self.connect_state, "url": self.connect_url, "error": self.connect_error}

    def disconnect(self) -> dict[str, Any]:
        self.stop_watch(remember=False)
        self._save_prefs(enabled=False)
        removed = self.disconnect_fn(self.settings_loader())
        with self.lock:
            self.connect_state, self.connect_url, self.connect_error = "idle", None, None
        return {"disconnected": removed}

    # ------------------------------------------------------------ watcher

    def start_watch(self, provider_name: str | None = None, allow_external: bool = False, *, remember: bool = True) -> dict[str, Any]:
        settings = self.settings_loader()
        policy = self.policy_loader()
        connected, account = self._account(settings)
        if not connected:
            raise self.ApiError(HTTPStatus.BAD_REQUEST, "Connect Gmail first.")
        name = provider_name or settings.provider
        consent = allow_external or settings.allow_external_processing
        try:
            provider = create_provider(settings, name, allow_external=consent)
        except ExternalProcessingNotAllowed:
            raise self.ApiError(HTTPStatus.FORBIDDEN, f"'{name}' sends attachments outside this computer. Tick the consent box or choose a local model.") from None
        except (ConfigError, ProviderError) as exc:
            raise self.ApiError(HTTPStatus.BAD_REQUEST, f"Model configuration error: {exc}") from None
        try:
            provider.health_check()
        except ProviderError as exc:
            raise self.ApiError(HTTPStatus.BAD_REQUEST, f"The model '{name}' is not ready: {str(exc).splitlines()[0][:300]}") from None
        try:
            client = self.client_factory(settings)
        except gm.GmailError as exc:
            raise self.ApiError(HTTPStatus.BAD_REQUEST, str(exc).splitlines()[0][:300]) from None

        self.stop_watch(remember=False)
        watcher = gm.GmailWatcher(settings, policy, provider, client, account=account)
        watcher.start()
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        with self.lock:
            self.watch = {"running": True, "provider": name, "model_id": provider.model_id, "external": provider.is_external,
                          "started_at": _now(), "last_check": None, "last_error": None, "emails_this_session": 0,
                          "attachments_this_session": 0, "checking": False}
        self.thread = threading.Thread(target=self._loop, args=(watcher, self.stop_event, self.wake_event), name="gmail-watch", daemon=True)
        self.thread.start()
        if remember:
            self._save_prefs(enabled=True, provider=name, consent=bool(allow_external))
        return self.watch

    def stop_watch(self, *, remember: bool = True) -> dict[str, Any]:
        if self.thread and self.thread.is_alive():
            self.stop_event.set()
            self.wake_event.set()
            self.thread.join(timeout=5)
        with self.lock:
            self.watch["running"] = False
        if remember:
            self._save_prefs(enabled=False)
        return self.watch

    def check_now(self) -> dict[str, Any]:
        if not (self.thread and self.thread.is_alive()):
            raise self.ApiError(HTTPStatus.CONFLICT, "Automatic classification is off.")
        self.wake_event.set()
        return {"ok": True}

    def _loop(self, watcher: gm.GmailWatcher, stop: threading.Event, wake: threading.Event) -> None:
        delay = watcher.cfg.poll_seconds
        while not stop.is_set():
            with self.lock:
                self.watch["checking"] = True
            try:
                result = watcher.poll_once()
                with self.lock:
                    self.watch.update(last_check=_now(), last_error=None)
                    if result.run:
                        self.watch["emails_this_session"] += len(result.emails)
                        self.watch["attachments_this_session"] += len(result.run.report.documents)
                        self.watch["last_run"] = result.run.output_dir.name
                delay = watcher.cfg.poll_seconds
            except gm.GmailAuthError as exc:
                with self.lock:
                    self.watch.update(running=False, last_error=str(exc).splitlines()[0][:300])
                return
            except Exception as exc:  # noqa: BLE001 - keep watching; show the problem on the page
                message = str(exc).splitlines()[0][:300] if isinstance(exc, gm.GmailError) else f"{type(exc).__name__} while checking mail"
                log.warning("Gmail watcher: %s", message)
                with self.lock:
                    self.watch.update(last_check=_now(), last_error=message)
                delay = min(delay * 2, 600)
            finally:
                with self.lock:
                    self.watch["checking"] = False
            wake.wait(delay)
            wake.clear()

    def autostart(self) -> None:
        """Turn the watcher back on when the dashboard starts, if it was on before."""
        prefs = self._prefs()
        if not prefs.get("enabled"):
            return
        try:
            self.start_watch(prefs.get("provider"), bool(prefs.get("consent")), remember=False)
        except Exception as exc:  # noqa: BLE001 - the page shows why it is off
            message = getattr(exc, "message", None) or str(exc)
            with self.lock:
                self.watch = {"running": False, "last_error": f"Could not resume automatic classification: {message[:300]}"}
