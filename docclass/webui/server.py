"""A small local web server that puts a dashboard in front of the pipeline.

Security model (this server can start scans and send content to a model):

* Binds to 127.0.0.1 only. Never exposed on the network.
* Every ``/api`` request must carry a per-launch random token in the
  ``X-DocClass-Token`` header. The token is embedded in the page this server
  serves; a custom header also forces a CORS preflight, which this server never
  approves, so other websites cannot call the API (CSRF).
* The ``Host`` header must be ``127.0.0.1:<port>`` or ``localhost:<port>``,
  which blocks DNS-rebinding attacks from reading the page or the token.
* Strict Content-Security-Policy, no third-party scripts, fonts or CDNs. The
  page renders all document-derived text with ``textContent`` (never as HTML),
  because filenames and model reasoning come from untrusted documents.
* External providers still need explicit consent: either the configured
  ``allow_external_processing`` setting or a per-scan checkbox in the UI.
* Report files are only served from the configured output folder; run names
  are validated so a request cannot reach other paths.

Only the standard library is used (no web framework to install).
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from ..config import ConfigError, Policy, Settings
from ..providers import PROVIDER_TYPES, ExternalProcessingNotAllowed, ProviderError, create_provider
from ..records import DocumentRecord

log = logging.getLogger("docclass.webui")

STATIC_DIR = Path(__file__).resolve().parent / "static"
# Explicit types: on Windows `mimetypes` reads the registry, which often maps .js to text/plain
# (and with nosniff the browser would then refuse to run the script).
STATIC_FILES = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
TOKEN_HEADER = "X-DocClass-Token"
MAX_BODY_BYTES = 64 * 1024
RUN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,119}$")
REPORT_FILES = {"csv": "classification_results.csv", "json": "classification_results.json", "log": "run.log"}

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

FOLDER_PICKER_SCRIPT = r"""
import sys
try:
    import tkinter as tk
    from tkinter import filedialog
except Exception:
    sys.exit(2)
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
path = filedialog.askdirectory(title="Choose a folder to classify", mustexist=True)
root.destroy()
sys.stdout.write(path or "")
"""


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------- jobs


def record_summary(rec: DocumentRecord) -> dict[str, Any]:
    return {
        "document_id": rec.document_id,
        "filename": rec.filename,
        "relative_path": rec.relative_path,
        "document_type": rec.document_type,
        "classification": rec.classification,
        "confidence": rec.confidence,
        "review_level": rec.review.level,
        "processing_status": rec.processing_status,
        "prompt_injection_suspected": rec.prompt_injection_suspected,
    }


@dataclass
class Job:
    job_id: str
    folder: str
    provider: str
    model_id: str
    external: bool
    mock: bool
    recursive: bool
    review: bool = False            # second-opinion reviewer agent runs after classification
    reviewer_model: str | None = None
    phase: str = "classify"         # classify | review
    review_total: int | None = None
    review_done: int = 0
    state: str = "starting"  # starting | checking | running | done | failed
    message: str = ""
    total: int | None = None
    done: int = 0
    records: list[dict[str, Any]] = field(default_factory=list)
    run_name: str | None = None
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "folder": self.folder,
            "provider": self.provider,
            "model_id": self.model_id,
            "external": self.external,
            "mock": self.mock,
            "recursive": self.recursive,
            "review": self.review,
            "reviewer_model": self.reviewer_model,
            "phase": self.phase,
            "review_total": self.review_total,
            "review_done": self.review_done,
            "state": self.state,
            "message": self.message,
            "total": self.total,
            "done": self.done,
            "records": list(self.records),
            "run_name": self.run_name,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class AppState:
    """Shared state for the server: configuration loaders and the scan job.

    Settings and policy are re-read for every scan, so edits to the YAML files
    apply without restarting the server.
    """

    def __init__(
        self,
        settings_loader: Callable[[], Settings],
        policy_loader: Callable[[], Policy],
        *,
        token: str | None = None,
        folder_picker: Callable[[], str | None] | None = None,
        opener: Callable[[Path], None] | None = None,
        mail_service: Any = None,
    ):
        self.settings_loader = settings_loader
        self.policy_loader = policy_loader
        self.token = token or secrets.token_urlsafe(32)
        self.folder_picker = folder_picker or pick_folder_dialog
        self.opener = opener or _default_opener
        self.lock = threading.Lock()
        self.job: Job | None = None
        self.thread: threading.Thread | None = None
        from .mail import MailService

        self.mail = mail_service or MailService(settings_loader, policy_loader, api_error=ApiError)

    # ------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        settings = self.settings_loader()
        policy = self.policy_loader()
        providers = []
        for name, cfg in settings.providers.items():
            entry: dict[str, Any] = {"name": name, "type": cfg.get("type")}
            try:
                prov = PROVIDER_TYPES[cfg["type"]](name, cfg)
                entry.update(model_id=prov.model_id, external=prov.is_external, mock=prov.type == "mock")
            except Exception as exc:  # noqa: BLE001
                entry.update(model_id=None, external=False, mock=False, error=f"misconfigured: {type(exc).__name__}")
            providers.append(entry)
        return {
            "version": __version__,
            "default_provider": settings.provider,
            "allow_external_processing": settings.allow_external_processing,
            "recursive_default": settings.scan.recursive,
            "reviewer": {
                "enabled_default": settings.reviewer.enabled,
                "provider": settings.reviewer.provider,
                "model_id": (settings.providers.get(settings.reviewer.provider or "", {}) or {}).get("model"),
                "scope": settings.reviewer.scope,
            },
            "output_dir": str(settings.output_dir),
            "providers": providers,
            "policy": {
                "name": policy.name,
                "version": policy.version,
                "levels": [{"name": lv.name, "description": lv.description} for lv in policy.levels],
                "checklist": [{"id": q.id, "level": q.level, "question": q.question} for q in policy.checklist.questions] if policy.checklist else [],
                "undetermined_label": policy.undetermined_label,
                "high_confidence_min": policy.review.high_confidence_min,
                "review_recommended_min": policy.review.review_recommended_min,
            },
            "job": self.job.snapshot() if self.job else None,
        }

    def check_providers(self) -> list[dict[str, Any]]:
        settings = self.settings_loader()
        results = []
        for name, cfg in settings.providers.items():
            try:
                prov = PROVIDER_TYPES[cfg["type"]](name, cfg)
            except Exception as exc:  # noqa: BLE001
                results.append({"name": name, "ready": False, "detail": f"misconfigured: {type(exc).__name__}"})
                continue
            if prov.is_external and not settings.allow_external_processing:
                results.append({"name": name, "ready": None, "detail": "Not checked: external processing is disabled in settings."})
                continue
            try:
                prov.health_check()
                results.append({"name": name, "ready": True, "detail": "Ready"})
            except ProviderError as exc:
                results.append({"name": name, "ready": False, "detail": str(exc).splitlines()[0][:400]})
        return results

    # -------------------------------------------------------------- scan

    def start_scan(self, body: dict[str, Any]) -> dict[str, Any]:
        from ..reports import OutputLocationError, ensure_output_outside_input

        folder_raw = str(body.get("folder") or "").strip().strip('"')
        if not folder_raw:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Choose a folder to classify.")
        folder = Path(folder_raw).expanduser()
        if not folder.is_dir():
            raise ApiError(HTTPStatus.BAD_REQUEST, "That folder does not exist or is not a folder.")
        folder = folder.resolve()

        settings = self.settings_loader()
        policy = self.policy_loader()
        provider_name = str(body.get("provider") or settings.provider)
        if provider_name not in settings.providers:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"Unknown provider '{provider_name}'.")
        recursive = bool(body.get("recursive", settings.scan.recursive))
        allow_external = settings.allow_external_processing or body.get("allow_external") is True

        try:
            provider = create_provider(settings, provider_name, allow_external=allow_external)
        except ExternalProcessingNotAllowed:
            raise ApiError(
                HTTPStatus.FORBIDDEN,
                f"'{provider_name}' sends document content outside this computer. Tick the consent box to allow it for this scan.",
            ) from None
        except (ConfigError, ProviderError) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"Provider configuration error: {exc}") from None

        review = body.get("review") if isinstance(body.get("review"), bool) else settings.reviewer.enabled
        reviewer_provider = None
        if review:
            reviewer_name = settings.reviewer_provider_for(provider_name)
            try:
                reviewer_provider = create_provider(settings, reviewer_name, allow_external=allow_external)
            except ExternalProcessingNotAllowed:
                raise ApiError(
                    HTTPStatus.FORBIDDEN,
                    f"The reviewer '{reviewer_name}' sends document content outside this computer. Tick the consent box or turn off the second opinion.",
                ) from None
            except (ConfigError, ProviderError) as exc:
                raise ApiError(HTTPStatus.BAD_REQUEST, f"Reviewer configuration error: {exc}") from None

        run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)
        out_dir = settings.output_dir / f"run_{run_id}"
        try:
            ensure_output_outside_input(out_dir, folder)
        except OutputLocationError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from None

        with self.lock:
            if self.job and self.job.state in {"starting", "checking", "running"}:
                raise ApiError(HTTPStatus.CONFLICT, "A scan is already running. Wait for it to finish.")
            job = Job(
                job_id=run_id,
                folder=str(folder),
                provider=provider.name,
                model_id=provider.model_id,
                external=provider.is_external,
                mock=provider.type == "mock",
                recursive=recursive,
                review=reviewer_provider is not None,
                reviewer_model=reviewer_provider.model_id if reviewer_provider else None,
            )
            self.job = job
            self.thread = threading.Thread(
                target=self._run_job,
                args=(job, settings, policy, provider, folder, out_dir, recursive, reviewer_provider),
                daemon=True,
                name="docclass-scan",
            )
            self.thread.start()
        return job.snapshot()

    def _run_job(self, job: Job, settings, policy, provider, folder: Path, out_dir: Path, recursive: bool, reviewer=None) -> None:
        from ..pipeline import ClassificationPipeline

        try:
            job.state, job.message = "checking", f"Connecting to {provider.name}..."
            provider.health_check()
            job.state, job.message = "running", "Finding documents..."
            pipeline = ClassificationPipeline(settings, policy, provider)

            def discovered(files):
                job.total = len(files)
                job.message = f"Classifying {len(files)} document(s)..." if files else "No documents found in this folder."

            def progress(i, total, rec):
                job.records.append(record_summary(rec))
                job.done = i
                job.message = f"Classified {i} of {total}"

            result = pipeline.run(folder, output_dir=out_dir, recursive=recursive, on_progress=progress, on_discovered=discovered)
            job.run_name = result.output_dir.name
            note = ""
            if reviewer is not None and result.report.documents:
                note = self._review_job(job, settings, policy, reviewer, result.json_path)
            job.state, job.message = "done", "Scan complete." + note
        except ProviderError as exc:
            job.state, job.message = "failed", f"The model provider '{provider.name}' is not ready: {str(exc).splitlines()[0]}"
        except Exception as exc:  # noqa: BLE001 - report, never crash the server
            log.exception("Scan failed")
            job.state, job.message = "failed", f"Scan failed: {type(exc).__name__}: {str(exc)[:300]}"
        finally:
            job.finished_at = datetime.now().isoformat(timespec="seconds")

    def _review_job(self, job: Job, settings, policy, reviewer, json_path: Path) -> str:
        """Second opinion on a finished run; returns a short note for the final message."""
        from ..reviewer import run_review

        job.phase, job.message = "review", f"Connecting to the reviewer ({reviewer.name})..."
        try:
            reviewer.health_check()
        except ProviderError as exc:
            return f" The reviewer was not available ({str(exc).splitlines()[0]}), so results were not double-checked."
        job.message = "Reviewer agent: re-reading documents for a second opinion..."
        index = {r["relative_path"]: i for i, r in enumerate(job.records)}

        def progress(i, total, rec):
            job.review_total, job.review_done = total, i
            job.message = f"Reviewer agent checked {i} of {total}"
            if rec.relative_path in index:
                job.records[index[rec.relative_path]] = record_summary(rec)

        _, summary = run_review(json_path, settings, policy, reviewer, scope=settings.reviewer.scope, on_progress=progress)
        return (
            f" Reviewer agent: {summary.confirmed} confirmed, {summary.raised} raised, "
            f"{summary.higher_flagged} higher opinions flagged, {summary.higher_kept} kept at the higher level, "
            f"{summary.not_reviewed} could not be checked."
        )

    def wait(self, timeout: float | None = None) -> None:
        if self.thread:
            self.thread.join(timeout)

    # ------------------------------------------------------------ reports

    def _output_dir(self) -> Path:
        return self.settings_loader().output_dir.resolve()

    def _run_dir(self, name: str) -> Path:
        if not RUN_NAME_RE.match(name) or ".." in name:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid run name.")
        base = self._output_dir()
        path = (base / name).resolve()
        if path.parent != base or not (path / REPORT_FILES["json"]).is_file():
            raise ApiError(HTTPStatus.NOT_FOUND, "Run not found.")
        return path

    def list_runs(self) -> list[dict[str, Any]]:
        base = self._output_dir()
        runs = []
        if not base.is_dir():
            return runs
        for d in base.iterdir():
            report = d / REPORT_FILES["json"]
            if not d.is_dir() or not RUN_NAME_RE.match(d.name) or not report.is_file():
                continue
            try:
                data = json.loads(report.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            runs.append(
                {
                    "name": d.name,
                    "run_id": data.get("run_id"),
                    "started_at": data.get("started_at"),
                    "completed_at": data.get("completed_at"),
                    "input_folder": data.get("input_folder"),
                    "provider": data.get("provider"),
                    "model_id": data.get("model_id"),
                    "external_processing": data.get("external_processing"),
                    "summary": data.get("summary"),
                }
            )
        runs.sort(key=lambda r: r.get("completed_at") or "", reverse=True)
        return runs

    def get_run(self, name: str) -> dict[str, Any]:
        return json.loads((self._run_dir(name) / REPORT_FILES["json"]).read_text(encoding="utf-8"))

    def open_report(self, name: str, kind: str) -> None:
        if kind not in REPORT_FILES:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Unknown report file.")
        path = self._run_dir(name) / REPORT_FILES[kind]
        if not path.is_file():
            raise ApiError(HTTPStatus.NOT_FOUND, "Report file not found.")
        self.opener(path)

    def pick_folder(self) -> str | None:
        return self.folder_picker()


def pick_folder_dialog() -> str | None:
    """Open the operating system's folder picker (in a child process, because
    Tk must own the main thread). Returns None if the user cancels."""
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", FOLDER_PICKER_SCRIPT], capture_output=True, text=True, timeout=600, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, f"Could not open the folder picker ({type(exc).__name__}). Type the path instead.") from None
    if proc.returncode == 2:
        raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "The folder picker is not available on this system. Type the path instead.")
    path = proc.stdout.strip()
    return str(Path(path)) if path else None


def _default_opener(path: Path) -> None:
    from ..cli import open_path

    open_path(path)


# ------------------------------------------------------------------- server


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second process bind a port that is already in
    # use, so an occupied port would be silently shared instead of skipped.
    allow_reuse_address = not sys.platform.startswith("win")

    def __init__(self, address, state: AppState):
        self.state = state
        super().__init__(address, Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/"


class Handler(BaseHTTPRequestHandler):
    server: DashboardServer
    server_version = "docclass-ui"
    sys_version = ""

    def log_message(self, fmt, *args):  # keep the console quiet; nothing sensitive in URLs anyway
        log.debug("%s - %s", self.address_string(), fmt % args)

    # ---------------------------------------------------------- helpers

    def _security_headers(self) -> None:
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _token_ok(self) -> bool:
        return hmac.compare_digest(self.headers.get(TOKEN_HEADER, ""), self.server.state.token)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request too large.")
        if not length:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Request body must be JSON.") from None
        if not isinstance(data, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Request body must be a JSON object.")
        return data

    # ---------------------------------------------------------- routing

    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self):  # noqa: N802
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        path = self.path.split("?", 1)[0]
        if not self._host_ok():
            self._send(HTTPStatus.MISDIRECTED_REQUEST, b"Invalid Host header", "text/plain; charset=utf-8")
            return
        try:
            if path.startswith("/api/"):
                if not self._origin_ok() or not self._token_ok():
                    raise ApiError(HTTPStatus.FORBIDDEN, "Missing or invalid session token. Reload the page.")
                self._api(method, path)
            elif method == "GET":
                self._static(path)
            else:
                raise ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed.")
        except ApiError as exc:
            self._json(exc.status, {"error": exc.message})
        except ConfigError as exc:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Configuration error: {exc}"})
        except Exception as exc:  # noqa: BLE001
            log.exception("Unhandled error for %s %s", method, path)
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Internal error: {type(exc).__name__}"})

    def _static(self, path: str) -> None:
        if path in {"/", "/index.html"}:
            html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
            html = html.replace("{{TOKEN}}", self.server.state.token).replace("{{VERSION}}", __version__)
            self._send(HTTPStatus.OK, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        name = path.removeprefix("/static/")
        if path.startswith("/static/") and name in STATIC_FILES:
            self._send(HTTPStatus.OK, (STATIC_DIR / name).read_bytes(), STATIC_FILES[name])
            return
        raise ApiError(HTTPStatus.NOT_FOUND, "Not found.")

    def _api(self, method: str, path: str) -> None:
        state = self.server.state
        parts = [p for p in path.split("/") if p][1:]  # drop "api"
        route = (method, *parts[:1])

        if route == ("GET", "status"):
            self._json(HTTPStatus.OK, state.status())
        elif route == ("POST", "providers") and parts[1:] == ["check"]:
            self._json(HTTPStatus.OK, {"providers": state.check_providers()})
        elif route == ("POST", "pick-folder"):
            self._json(HTTPStatus.OK, {"folder": state.pick_folder()})
        elif route == ("POST", "scan"):
            self._json(HTTPStatus.ACCEPTED, state.start_scan(self._body()))
        elif route == ("GET", "job"):
            self._json(HTTPStatus.OK, {"job": state.job.snapshot() if state.job else None})
        elif route == ("GET", "runs") and len(parts) == 1:
            self._json(HTTPStatus.OK, {"runs": state.list_runs()})
        elif route == ("GET", "runs") and len(parts) == 2:
            self._json(HTTPStatus.OK, state.get_run(parts[1]))
        elif route == ("POST", "runs") and len(parts) == 3 and parts[2] == "open":
            state.open_report(parts[1], str(self._body().get("file", "")))
            self._json(HTTPStatus.OK, {"ok": True})
        elif route == ("GET", "gmail") and parts[1:] == ["status"]:
            self._json(HTTPStatus.OK, state.mail.status())
        elif route == ("POST", "gmail") and parts[1:] == ["connect"]:
            self._json(HTTPStatus.ACCEPTED, state.mail.start_connect())
        elif route == ("POST", "gmail") and parts[1:] == ["disconnect"]:
            self._json(HTTPStatus.OK, state.mail.disconnect())
        elif route == ("POST", "gmail") and parts[1:] == ["watch"]:
            body = self._body()
            if body.get("enabled"):
                result = state.mail.start_watch(str(body.get("provider") or "") or None, bool(body.get("allow_external")))
            else:
                result = state.mail.stop_watch()
            self._json(HTTPStatus.OK, {"watch": result})
        elif route == ("POST", "gmail") and parts[1:] == ["check"]:
            self._json(HTTPStatus.OK, state.mail.check_now())
        else:
            raise ApiError(HTTPStatus.NOT_FOUND, "Unknown API endpoint.")


def make_server(state: AppState, port: int = 8765) -> DashboardServer:
    """Bind to 127.0.0.1. If the port is taken, try the next few, then any free port."""
    last_error: OSError | None = None
    for candidate in [port + i for i in range(10)] + [0] if port else [0]:
        try:
            return DashboardServer(("127.0.0.1", candidate), state)
        except OSError as exc:
            last_error = exc
    raise OSError(f"Could not start the dashboard server: {last_error}")


def serve(state: AppState, port: int = 8765, open_browser: bool = True, announce: Callable[[str], None] = print) -> None:
    server = make_server(state, port)
    # Resume automatic email classification if it was on (in the background: the model check can take a while).
    threading.Thread(target=state.mail.autostart, name="gmail-autostart", daemon=True).start()
    announce(f"Dashboard running at {server.url}")
    announce("Only this computer can reach it. Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(server.url)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
