"""Batch orchestration: scan -> extract -> rules -> model -> decide -> report.

Each document is processed independently; a failure in one document is
recorded in its report row and never stops the batch.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import __version__
from .classifier import ClassificationOutcome, Classifier
from .config import Policy, Settings
from .decision import Decision, decide
from .extraction import ExtractionResult, ExtractionStatus, document_type_for, extract_document, unavailable
from .logging_utils import close_handler, setup_run_logging
from .providers import LLMProvider
from .records import (
    DocumentRecord,
    EvidenceRef,
    ExtractionInfo,
    ModelInfo,
    ReviewInfo,
    RunReport,
    RunSummary,
)
from .reports import ensure_output_outside_input, write_reports
from .rules import RuleEngine, RuleHit
from .scanner import DiscoveredFile, scan_folder

log = logging.getLogger("docclass.pipeline")

ProgressCallback = Callable[[int, int, DocumentRecord], None]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stable_document_id(path: Path) -> str:
    key = os.path.normcase(str(path.resolve()))
    return "doc_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


@dataclass
class RunResult:
    report: RunReport
    csv_path: Path
    json_path: Path
    output_dir: Path
    log_path: Path


class ClassificationPipeline:
    def __init__(self, settings: Settings, policy: Policy, provider: LLMProvider, *, sleep=time.sleep):
        self.settings = settings
        self.policy = policy
        self.provider = provider
        self.engine = RuleEngine(policy)
        self.classifier = Classifier(policy, settings, provider, self.engine, sleep=sleep)
        self._provider_disabled: str | None = None

    # ------------------------------------------------------------------ batch

    def discover(self, input_folder: Path, recursive: bool | None = None) -> list[DiscoveredFile]:
        scan = self.settings.scan if recursive is None else replace(self.settings.scan, recursive=recursive)
        return scan_folder(input_folder, scan, exclude=[self.settings.output_dir])

    def run(
        self,
        input_folder: Path | str,
        *,
        output_dir: Path | None = None,
        recursive: bool | None = None,
        on_progress: ProgressCallback | None = None,
        on_discovered: Callable[[list[DiscoveredFile]], None] | None = None,
    ) -> RunResult:
        input_dir = Path(input_folder).expanduser().resolve()
        started = now_iso()
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)
        out_dir = Path(output_dir) if output_dir else self.settings.output_dir / f"run_{run_id}"
        ensure_output_outside_input(out_dir, input_dir)
        recursive = self.settings.scan.recursive if recursive is None else recursive

        files = self.discover(input_dir, recursive)
        if on_discovered:
            on_discovered(files)
        log_path = out_dir / "run.log"
        handler = setup_run_logging(log_path, self.settings.log_level, self.engine)
        try:
            log.info("Run %s: %d file(s) in %s, provider=%s", run_id, len(files), input_dir, self.provider.describe())
            records: list[DocumentRecord] = []
            for i, f in enumerate(files, start=1):
                record = self.process_file(f)
                records.append(record)
                log.info(
                    "[%d/%d] %s -> %s (%d) review=%s status=%s",
                    i, len(files), f.relative_path, record.classification, record.confidence, record.review.level, record.processing_status,
                )
                if on_progress:
                    on_progress(i, len(files), record)

            report = RunReport(
                run_id=run_id,
                started_at=started,
                completed_at=now_iso(),
                input_folder=str(input_dir),
                recursive=recursive,
                provider=self.provider.name,
                model_id=self.provider.model_id,
                external_processing=self.provider.is_external,
                policy={
                    "name": self.policy.name,
                    "version": self.policy.version,
                    "sha256": self.policy.sha256,
                    "path": str(self.policy.source_path or ""),
                },
                limits={
                    "max_file_size_mb": self.settings.limits.max_file_size_mb,
                    "max_chars_for_llm": self.classifier.content_budget(),
                    "max_pages": self.settings.limits.max_pages,
                    "max_rows_per_sheet": self.settings.limits.max_rows_per_sheet,
                    "redact_secrets_before_llm": self.settings.redact_secrets_before_llm,
                    "tool_version": __version__,
                },
                summary=self.summarize(records),
                documents=records,
            )
            csv_path, json_path = write_reports(report, out_dir)
            log.info("Reports written to %s", out_dir)
        finally:
            close_handler(handler)
        return RunResult(report, csv_path, json_path, out_dir, log_path)

    def summarize(self, records: list[DocumentRecord]) -> RunSummary:
        counts = Counter(r.classification for r in records)
        by_class = {lvl: counts.get(lvl, 0) for lvl in self.policy.level_names}
        by_class[self.policy.undetermined_label] = counts.get(self.policy.undetermined_label, 0)
        return RunSummary(
            total_documents=len(records),
            by_classification=by_class,
            review_required=sum(r.review.required for r in records),
            review_recommended=sum(r.review.level == "recommended" for r in records),
            errors=sum(bool(r.processing_errors) for r in records),
            unsupported=sum(r.processing_status == "unsupported" for r in records),
        )

    # --------------------------------------------------------------- document

    def process_file(self, f: DiscoveredFile) -> DocumentRecord:
        try:
            return self._process(f)
        except Exception as exc:  # noqa: BLE001 - never let one document stop the batch
            log.exception("Unexpected failure while processing %s", f.relative_path)
            extraction = unavailable(document_type_for(f.path), f"Internal processing error: {type(exc).__name__}")
            decision = decide(self.policy, self.engine, extraction, [], None)
            return self._record(f, None, extraction, [], None, decision, [f"Internal processing error: {type(exc).__name__}"])

    def _process(self, f: DiscoveredFile) -> DocumentRecord:
        errors: list[str] = []
        file_hash = None
        try:
            if f.size_bytes <= self.settings.limits.max_file_size_bytes:
                file_hash = file_sha256(f.path)
        except OSError as exc:
            errors.append(f"Could not hash file: {type(exc).__name__}")

        extraction = extract_document(f.path, self.settings.limits)
        errors.extend(self.engine.redact(e) for e in extraction.errors)

        hits: list[RuleHit] = []
        outcome: ClassificationOutcome | None = None
        if extraction.status != ExtractionStatus.UNAVAILABLE:
            hits = self.engine.scan(extraction.segments)
            if self._provider_disabled:
                outcome = ClassificationOutcome(error=f"model skipped: {self._provider_disabled}")
            else:
                outcome = self.classifier.classify(filename=f.path.name, extraction=extraction, hits=hits)
                if outcome.fatal_error:
                    self._provider_disabled = outcome.error
                    log.error("Provider disabled for the rest of this run: %s", outcome.error)
            if outcome.error:
                errors.append(outcome.error)
        decision = decide(self.policy, self.engine, extraction, hits, outcome)
        return self._record(f, file_hash, extraction, hits, outcome, decision, errors)

    def _record(
        self,
        f: DiscoveredFile,
        file_hash: str | None,
        extraction: ExtractionResult,
        hits: list[RuleHit],
        outcome: ClassificationOutcome | None,
        decision: Decision,
        errors: list[str],
    ) -> DocumentRecord:
        out = outcome.output if outcome else None
        evidence: list[EvidenceRef] = []
        if outcome:
            for e in outcome.evidence:
                evidence.append(
                    EvidenceRef(
                        source="model",
                        location=e["location"],
                        criterion_id=e["criterion_id"],
                        description=e["description"],
                        excerpt=e["excerpt"],
                        verified=e["verified"],
                    )
                )
        for h in hits:
            if h.strength == "weak" and h.kind != "injection":
                continue
            for loc in h.locations[:5]:
                evidence.append(
                    EvidenceRef(source="rule", location=loc, rule_id=h.rule_id, criterion_id=h.criterion, description=f"{h.name} ({h.count} match(es) in document)")
                )

        categories = list(out.sensitive_data_categories) if out else []
        categories += [h.name for h in hits if h.kind == "sensitive_data" and h.strength != "weak"]

        if not f.supported:
            status = "unsupported"
        elif decision.classification == self.policy.undetermined_label:
            status = "not_classified"
        elif errors:
            status = "classified_with_errors"
        else:
            status = "classified"

        metadata = {k: v for k, v in extraction.metadata.items()}
        return DocumentRecord(
            document_id=stable_document_id(f.path),
            file_hash_sha256=file_hash,
            filename=f.path.name,
            file_path=str(f.path),
            relative_path=f.relative_path,
            file_size_bytes=f.size_bytes,
            file_modified=datetime.fromtimestamp(f.modified_ts, timezone.utc).isoformat(timespec="seconds"),
            document_type=(out.document_type if out else extraction.document_type) or extraction.document_type,
            document_purpose=out.document_purpose if out else None,
            classification=decision.classification,
            confidence=decision.confidence,
            confidence_band=decision.confidence_band,
            confidence_factors=[x.to_dict() for x in decision.factors],
            classification_basis=decision.basis,
            model_classification=out.classification if out else None,
            checklist=dict(out.checklist) if out else {},
            checklist_level=self.policy.checklist_level(out.checklist) if out else None,
            reasoning_summary=decision.reasoning,
            policy_rules_triggered=decision.rules_triggered,
            evidence=evidence,
            deterministic_findings=[h.to_dict() for h in hits],
            sensitive_data_categories=list(dict.fromkeys(categories)),
            prompt_injection_suspected=decision.prompt_injection_suspected,
            extraction=ExtractionInfo(
                status=extraction.status.value,
                truncated_for_analysis=bool(outcome and outcome.truncated_for_analysis),
                characters_extracted=extraction.char_count,
                characters_analyzed_by_model=outcome.analyzed_chars if outcome and outcome.ok else 0,
                warnings=extraction.warnings,
                metadata=metadata,
            ),
            review=ReviewInfo(required=decision.review_required, level=decision.review_level, reasons=decision.review_reasons),
            processing_status=status,
            processing_errors=list(dict.fromkeys(errors)),
            model=ModelInfo(
                provider=self.provider.name,
                provider_type=self.provider.type,
                model_id=(outcome.model_id if outcome and outcome.model_id else None),
                external_processing=self.provider.is_external and bool(outcome and outcome.attempts),
                attempts=outcome.attempts if outcome else 0,
            ),
            policy_version=self.policy.version,
            classified_at=now_iso(),
        )
