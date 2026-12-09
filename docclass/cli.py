"""Command-line interface.

    docclass                                 interactive mode
    docclass classify <folder> [options]     classify a folder
    docclass providers [--check]             list / test configured model providers
    docclass make-samples <folder>           create the synthetic test documents
    docclass evaluate <results.json>         compare a run with the sample ground truth
    docclass schema                          print the JSON schema of the report
    docclass ui [--port N]                   open the web dashboard (this computer only)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import PROJECT_ROOT, ConfigError, load_policy, load_settings
from .providers import ExternalProcessingNotAllowed, ProviderError, create_provider
from .records import DocumentRecord, RunReport

EXPECTED_LABELS = PROJECT_ROOT / "samples" / "expected_labels.yaml"


def _out(msg: str = "") -> None:
    print(msg, flush=True)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def open_path(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except OSError as exc:
        _err(f"Could not open {path}: {exc}")


# ------------------------------------------------------------------ classify


def _progress(i: int, total: int, rec: DocumentRecord) -> None:
    width = len(str(total))
    review = {"none": "", "recommended": "review recommended", "required": "REVIEW REQUIRED"}[rec.review.level]
    name = rec.relative_path if len(rec.relative_path) <= 44 else "..." + rec.relative_path[-41:]
    _out(f"  [{i:>{width}}/{total}] {name:<44} {rec.classification:<13} {rec.confidence:>3}  {review}")


def _review_progress(i: int, total: int, rec: DocumentRecord) -> None:
    width = len(str(total))
    name = rec.relative_path if len(rec.relative_path) <= 44 else "..." + rec.relative_path[-41:]
    r = rec.reviewer_result
    note = {"confirmed": "confirmed", "raised": f"RAISED from {rec.first_classification}",
            "higher_flagged": f"reviewer said {r.proposed_classification if r else ''}; flagged",
            "higher_kept": f"reviewer said {r.proposed_classification if r else ''}; higher level kept",
            "not_reviewed": "could not review"}.get(r.outcome if r else "", "")
    _out(f"  [{i:>{width}}/{total}] {name:<44} {rec.classification:<13} {note}")


def run_reviewer_stage(json_path: Path, settings, policy, provider_name: str, allow_external: bool, scope: str) -> int:
    """Second opinion: an independent agent re-classifies each document and the higher level wins."""
    from .reviewer import run_review

    try:
        provider = create_provider(settings, provider_name, allow_external=allow_external)
    except ExternalProcessingNotAllowed as exc:
        _err(f"\nReviewer: {exc}")
        return 3
    except (ConfigError, ProviderError) as exc:
        _err(f"\nReviewer provider configuration error: {exc}")
        return 2
    _out(f"\nReviewer agent : {provider.describe()}  (independent second opinion; scope: {scope})")
    if provider.is_external:
        _out("               EXTERNAL processing enabled: document content will be sent to this provider.")
    try:
        provider.health_check()
    except ProviderError as exc:
        _err(f"\nThe reviewer provider '{provider.name}' is not ready:\n{exc}\nThe first agent's results were kept unreviewed.")
        return 2
    _, summary = run_review(json_path, settings, policy, provider, scope=scope, on_progress=_review_progress)
    _out(
        f"\nReviewer: {summary.reviewed} reviewed - {summary.confirmed} confirmed, {summary.raised} raised, "
        f"{summary.higher_flagged} higher opinions flagged, {summary.higher_kept} higher level kept, "
        f"{summary.not_reviewed} could not be reviewed; {summary.skipped} not in scope"
    )
    return 0


def print_summary(report: RunReport) -> None:
    s = report.summary
    _out("")
    _out("Classification summary")
    _out("-" * 40)
    for level, count in s.by_classification.items():
        note = "  (content could not be inspected)" if level == "UNDETERMINED" and count else ""
        _out(f"  {level:<14}{count:>5}{note}")
    _out("-" * 40)
    _out(f"  {'Total':<14}{s.total_documents:>5}")
    _out(f"  {'Review required':<20}{s.review_required:>5}")
    _out(f"  {'Review recommended':<20}{s.review_recommended:>5}")
    _out(f"  {'With errors':<20}{s.errors:>5}")
    _out(f"  {'Unsupported files':<20}{s.unsupported:>5}")


def run_classification(args, settings, policy, provider_name: str, allow_external: bool, review: bool = False) -> int:
    from .pipeline import ClassificationPipeline
    from .reports import OutputLocationError
    from .scanner import ScanError

    try:
        provider = create_provider(settings, provider_name, allow_external=allow_external)
    except ExternalProcessingNotAllowed as exc:
        _err(f"\n{exc}")
        return 3
    except (ConfigError, ProviderError) as exc:
        _err(f"\nProvider configuration error: {exc}")
        return 2

    _out(f"Model provider : {provider.describe()}")
    if provider.type == "mock":
        _out("               TEST MODE: mock responses, no real model. Results are NOT real classifications.")
    if provider.is_external:
        _out("               EXTERNAL processing enabled: document content will be sent to this provider.")
    try:
        provider.health_check()
    except ProviderError as exc:
        _err(f"\nThe model provider '{provider.name}' is not ready:\n{exc}")
        return 2

    pipeline = ClassificationPipeline(settings, policy, provider)
    output_dir = Path(args.output).expanduser() if getattr(args, "output", None) else None

    def discovered(files):
        supported = sum(f.supported for f in files)
        _out(f"Documents found: {len(files)} ({supported} supported, {len(files) - supported} unsupported)\n")
        if not files:
            _out("Nothing to classify.")

    _out(f"Input folder   : {Path(args.folder).expanduser().resolve()}")
    _out(f"Policy         : {policy.name} v{policy.version}")
    try:
        result = pipeline.run(args.folder, output_dir=output_dir, recursive=args.recursive, on_progress=_progress, on_discovered=discovered)
    except (ScanError, OutputLocationError) as exc:
        _err(f"\n{exc}")
        return 2
    report = result.report
    if review:
        run_reviewer_stage(result.json_path, settings, policy, settings.reviewer_provider_for(provider_name), allow_external, settings.reviewer.scope)
        from .review import load_report

        report = load_report(result.json_path)
    print_summary(report)
    _out("\nReports")
    _out(f"  CSV : {result.csv_path}")
    _out(f"  JSON: {result.json_path}")
    _out(f"  Log : {result.log_path}")
    if args.open:
        open_path(result.csv_path)
        open_path(result.json_path)
    return 0


def cmd_classify(args) -> int:
    settings = load_settings(args.settings)
    policy = load_policy(args.policy)
    review = settings.reviewer.enabled if args.review is None else args.review
    return run_classification(
        args, settings, policy, args.provider or settings.provider, args.allow_external or settings.allow_external_processing, review=review
    )


def cmd_review(args) -> int:
    settings = load_settings(args.settings)
    policy = load_policy(args.policy)
    results = Path(args.results).expanduser()
    if not results.is_file():
        _err(f"Results file not found: {results}")
        return 2
    provider_name = args.provider or settings.reviewer.provider or settings.provider
    allow_external = args.allow_external or settings.allow_external_processing
    code = run_reviewer_stage(results, settings, policy, provider_name, allow_external, args.scope or settings.reviewer.scope)
    if code == 0:
        from .review import load_report

        print_summary(load_report(results))
        _out(f"\nUpdated: {results} (and the CSV next to it)")
    return code


# --------------------------------------------------------------- interactive


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        value = ""
    return value or default


def cmd_interactive(args) -> int:
    settings = load_settings(args.settings)
    policy = load_policy(args.policy)
    _out(f"Document Classification Agent {__version__}")
    _out(f"Policy: {policy.name} v{policy.version}\n")

    while True:
        folder = _ask("Folder to classify").strip('"')
        if folder and Path(folder).expanduser().is_dir():
            break
        _out("  Please enter an existing folder path.")

    names = list(settings.providers)
    _out("\nModel providers:")
    for i, name in enumerate(names, 1):
        cfg = settings.providers[name]
        try:
            from .providers import PROVIDER_TYPES

            prov = PROVIDER_TYPES[cfg["type"]](name, cfg)
            tag = "TEST MODE" if prov.type == "mock" else ("EXTERNAL" if prov.is_external else "local")
            _out(f"  {i}. {name:<14} {prov.model_id:<28} [{tag}]")
        except Exception as exc:  # noqa: BLE001
            _out(f"  {i}. {name:<14} (misconfigured: {exc})")
    default_idx = str(names.index(settings.provider) + 1)
    choice = _ask("Choose provider", default_idx)
    provider_name = names[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(names) else choice

    recursive = _ask("Include subfolders? (y/N)", "n").lower().startswith("y")
    allow_external = settings.allow_external_processing
    cfg = settings.providers.get(provider_name, {})
    from .providers import PROVIDER_TYPES

    try:
        is_external = PROVIDER_TYPES[cfg["type"]](provider_name, cfg).is_external
    except Exception:  # noqa: BLE001
        is_external = False
    if is_external and not allow_external:
        _out(f"\nWARNING: provider '{provider_name}' sends document CONTENT outside this machine.")
        _out("Secret values are redacted first, but the remaining text is transmitted.")
        if _ask("Type 'yes' to allow external processing for this run", "no").lower() != "yes":
            _out("External processing not allowed. Choose a local provider or 'mock'.")
            return 3
        allow_external = True

    ns = argparse.Namespace(folder=folder, recursive=recursive, output=None, open=False)
    _out("")
    code = run_classification(ns, settings, policy, provider_name, allow_external, review=settings.reviewer.enabled)
    if code == 0 and _ask("\nOpen the reports now? (y/N)", "n").lower().startswith("y"):
        latest = max((p for p in settings.output_dir.glob("run_*") if p.is_dir()), key=lambda p: p.stat().st_mtime)
        open_path(latest / "classification_results.csv")
        open_path(latest / "classification_results.json")
    return code


# ------------------------------------------------------------ other commands


def cmd_providers(args) -> int:
    settings = load_settings(args.settings)
    from .providers import PROVIDER_TYPES

    _out(f"Default provider: {settings.provider}   external processing allowed: {settings.allow_external_processing}\n")
    for name, cfg in settings.providers.items():
        try:
            prov = PROVIDER_TYPES[cfg["type"]](name, cfg)
        except Exception as exc:  # noqa: BLE001
            _out(f"  {name:<14} misconfigured: {exc}")
            continue
        tag = "TEST MODE" if prov.type == "mock" else ("EXTERNAL" if prov.is_external else "local")
        status = ""
        if args.check:
            if prov.is_external and not settings.allow_external_processing:
                status = "not checked (external processing disabled)"
            else:
                try:
                    prov.health_check()
                    status = "ready"
                except ProviderError as exc:
                    status = "NOT READY: " + str(exc).splitlines()[0]
        _out(f"  {name:<14} {prov.type:<18} {prov.model_id:<28} [{tag}] {status}")
    return 0


def cmd_make_samples(args) -> int:
    from .samples import generate_samples

    dest = Path(args.folder).expanduser()
    made = generate_samples(dest)
    _out(f"Created {len(made)} synthetic documents in {dest.resolve()}")
    for p in made:
        _out(f"  {p.name}")
    return 0


def cmd_evaluate(args) -> int:
    from .evaluation import evaluate, format_evaluation

    policy = load_policy(args.policy)
    result = evaluate(Path(args.results), Path(args.expected))
    _out(format_evaluation(result, policy))
    return 0


def cmd_schema(args) -> int:
    schema = RunReport.model_json_schema()
    text = json.dumps(schema, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        _out(f"Schema written to {args.output}")
    else:
        _out(text)
    return 0


def cmd_ui(args) -> int:
    from .webui import AppState, serve

    # Validate once so configuration errors show here, not in the browser.
    load_settings(args.settings)
    load_policy(args.policy)
    state = AppState(lambda: load_settings(args.settings), lambda: load_policy(args.policy))
    serve(state, port=args.port, open_browser=not args.no_browser, announce=_out)
    return 0


# --------------------------------------------------------------------- gmail


def _clean_line(text: str, limit: int = 90) -> str:
    """Email headers are untrusted: no control characters (terminal escapes) on the console."""
    text = "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in str(text or ""))
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _print_mail_result(result) -> None:
    from datetime import datetime

    if not result.run:
        return
    by_message: dict[str, list[DocumentRecord]] = {}
    for rec in result.run.report.documents:
        by_message.setdefault((rec.source or {}).get("message_id", ""), []).append(rec)
    for mail in result.emails:
        recs = by_message.get(mail.message_id, [])
        _out(f"\n[{datetime.now():%H:%M:%S}] Email from {_clean_line(mail.sender, 60)} - \"{_clean_line(mail.subject, 70)}\" - {len(recs)} attachment(s)")
        for rec in recs:
            review = {"required": "  REVIEW REQUIRED", "recommended": "  review recommended"}.get(rec.review.level, "")
            _out(f"    {_clean_line(rec.filename, 40):<42} {rec.classification:<14} {rec.confidence:>3}{review}")
    _out(f"    Report: {result.run.output_dir}")


def cmd_gmail(args) -> int:
    from dataclasses import replace

    from . import gmail as gm

    settings = load_settings(args.settings)
    action = args.gmail_command
    if action == "disconnect":
        removed = gm.disconnect(settings)
        _out("Gmail disconnected: sign-in revoked and the saved token deleted." if removed else "Gmail was not connected.")
        return 0
    try:
        client_cfg = gm.load_client_config(settings.gmail.credentials_file)
        if action == "connect":
            account = gm.connect(settings, announce=_out, open_browser=(lambda _u: None) if args.no_browser else __import__("webbrowser").open)
            _out(f"Connected: {account} (read-only). Token saved to {settings.gmail.token_file}")
            _out("Next: docclass gmail watch")
            return 0
        store = gm.TokenStore(settings.gmail.token_file, client_cfg)
        if not store.connected:
            _err("Gmail is not connected yet. Run: docclass gmail connect")
            return 2
        client = gm.GmailClient(store)
        account = client.profile().get("emailAddress", store.account or "")
        if action == "status":
            state_path = settings.gmail.download_dir / ".gmail_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
            _out(f"Connected account : {account} (read-only)")
            _out(f"Watching          : label {settings.gmail.label}, '{settings.gmail.query}', every {settings.gmail.poll_seconds} s")
            _out(f"Attachments saved : {settings.gmail.download_dir}")
            _out(f"Last check        : {state.get('last_check', 'never')}")
            _out(f"Emails handled    : {len(state.get('processed', []))}")
            return 0
    except gm.GmailError as exc:
        _err(f"Gmail: {exc}")
        return 2

    # ---- watch
    policy = load_policy(args.policy)
    if args.interval:
        settings = replace(settings, gmail=replace(settings.gmail, poll_seconds=max(10, args.interval)))
    provider_name = args.provider or settings.provider
    allow_external = args.allow_external or settings.allow_external_processing
    try:
        provider = create_provider(settings, provider_name, allow_external=allow_external)
        provider.health_check()
    except ExternalProcessingNotAllowed as exc:
        _err(f"\n{exc}")
        return 3
    except (ConfigError, ProviderError) as exc:
        _err(f"\nThe model provider '{provider_name}' is not ready: {exc}")
        return 2
    review = settings.reviewer.enabled if args.review is None else args.review

    def after_review(json_path: Path) -> None:
        run_reviewer_stage(json_path, settings, policy, settings.reviewer_provider_for(provider_name), allow_external, settings.reviewer.scope)

    watcher = gm.GmailWatcher(settings, policy, provider, client, account=account, after_review=after_review if review else None)
    watcher.start(args.backfill_minutes)
    _out(f"Gmail account  : {account} (read-only; nothing in the mailbox is changed)")
    _out(f"Watching       : label {settings.gmail.label}, '{settings.gmail.query}', checked every {settings.gmail.poll_seconds} s")
    _out(f"Model provider : {provider.describe()}" + ("  - attachments are SENT to this external provider" if provider.is_external else ""))
    _out(f"Policy         : {policy.name} v{policy.version}")
    _out(f"Attachments    : saved to {settings.gmail.download_dir}" + ("" if settings.gmail.keep_attachments else " and deleted after classification"))
    _out("New mail only" + (f" (plus the last {args.backfill_minutes} min)" if args.backfill_minutes else "") + ". Press Ctrl+C to stop.")
    try:
        if args.once:
            _print_mail_result(watcher.poll_once())
            return 0
        watcher.run_forever(on_result=_print_mail_result, on_error=lambda exc: _err(f"Gmail: {exc}"))
    except gm.GmailError as exc:
        _err(f"Gmail: {exc}")
        return 2
    except KeyboardInterrupt:
        _out("\nStopped watching Gmail.")
    return 0


# ---------------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--settings", help="settings YAML (default: config/settings.yaml)")
    common.add_argument("--policy", help="classification policy YAML (default: config/classification_policy.yaml)")

    p = argparse.ArgumentParser(prog="docclass", description="AI Document Classification Agent", parents=[common])
    p.add_argument("--version", action="version", version=f"docclass {__version__}")
    sub = p.add_subparsers(dest="command")

    c = sub.add_parser("classify", parents=[common], help="classify every supported document in a folder")
    c.add_argument("folder", help="folder containing the documents")
    c.add_argument("-p", "--provider", help="model provider name from settings.yaml (e.g. ollama, anthropic, mock)")
    c.add_argument("-r", "--recursive", action="store_true", default=None, help="also scan subfolders (off by default)")
    c.add_argument("-o", "--output", help="output folder (default: output/run_<timestamp>; must be outside the input folder)")
    c.add_argument("--allow-external", action="store_true", help="allow sending content to an external provider for this run")
    c.add_argument("--open", action="store_true", help="open the CSV and JSON reports when finished")
    rv = c.add_mutually_exclusive_group()
    rv.add_argument("--review", dest="review", action="store_true", default=None, help="run the second-opinion reviewer agent after classifying")
    rv.add_argument("--no-review", dest="review", action="store_false", help="skip the reviewer agent (faster, single opinion)")
    c.set_defaults(func=cmd_classify)

    rw = sub.add_parser("review", parents=[common], help="run the second-opinion reviewer agent on an existing run")
    rw.add_argument("results", help="classification_results.json of the run to review (updated in place)")
    rw.add_argument("-p", "--provider", help="provider for the reviewer (default: reviewer.provider in settings.yaml)")
    rw.add_argument("--scope", choices=["below_top", "all"], help="below_top skips documents already at the highest level (default from settings)")
    rw.add_argument("--allow-external", action="store_true", help="allow sending content to an external provider for this review")
    rw.set_defaults(func=cmd_review)

    pr = sub.add_parser("providers", parents=[common], help="list configured model providers")
    pr.add_argument("--check", action="store_true", help="test that each local provider is reachable")
    pr.set_defaults(func=cmd_providers)

    s = sub.add_parser("make-samples", parents=[common], help="create synthetic test documents")
    s.add_argument("folder")
    s.set_defaults(func=cmd_make_samples)

    e = sub.add_parser("evaluate", parents=[common], help="score a run against ground-truth labels")
    e.add_argument("results", help="classification_results.json")
    e.add_argument("--expected", default=str(EXPECTED_LABELS), help="ground truth: YAML (default: samples/expected_labels.yaml) or a CSV answer key with filename and expected_class columns")
    e.set_defaults(func=cmd_evaluate)

    u = sub.add_parser("ui", parents=[common], help="open the web dashboard (reachable from this computer only)")
    u.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 (default 8765; the next free one is used if taken)")
    u.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    u.set_defaults(func=cmd_ui)

    g = sub.add_parser("gmail", parents=[common], help="classify attachments of incoming Gmail (read-only)")
    gsub = g.add_subparsers(dest="gmail_command", required=True)
    gc = gsub.add_parser("connect", parents=[common], help="one-time Google sign-in (opens your browser)")
    gc.add_argument("--no-browser", action="store_true", help="only print the sign-in link")
    gsub.add_parser("status", parents=[common], help="show the connected account and the last check")
    gsub.add_parser("disconnect", parents=[common], help="revoke the sign-in and delete the saved token")
    gw = gsub.add_parser("watch", parents=[common], help="classify attachments of new mail as it arrives")
    gw.add_argument("-p", "--provider", help="model provider (default: the configured provider)")
    gw.add_argument("--allow-external", action="store_true", help="allow sending attachments to an external provider")
    gw.add_argument("--interval", type=int, help="seconds between checks (default: gmail.poll_seconds, minimum 10)")
    gw.add_argument("--once", action="store_true", help="check once and exit")
    gw.add_argument("--backfill-minutes", type=int, default=0, help="also classify mail received in the last N minutes")
    gwr = gw.add_mutually_exclusive_group()
    gwr.add_argument("--review", dest="review", action="store_true", default=None, help="run the reviewer agent on each batch")
    gwr.add_argument("--no-review", dest="review", action="store_false", help="skip the reviewer agent")
    g.set_defaults(func=cmd_gmail)

    sc = sub.add_parser("schema", parents=[common], help="print the JSON schema of classification_results.json")
    sc.add_argument("-o", "--output")
    sc.set_defaults(func=cmd_schema)
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if not args.command:
            return cmd_interactive(args)
        return args.func(args)
    except ConfigError as exc:
        _err(f"Configuration error: {exc}")
        return 2
    except FileNotFoundError as exc:
        _err(f"File not found: {exc.filename}")
        return 2
    except KeyboardInterrupt:
        _err("\nInterrupted. Original documents were not modified.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
