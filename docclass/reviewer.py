"""Second-opinion reviewer agent.

After the first agent has classified a folder, the reviewer goes through the
published JSON report and, for each document in scope:

1. re-reads the ORIGINAL file itself (after checking its SHA-256 still matches the
   report, so a changed file is escalated rather than silently re-judged);
2. classifies it independently with its own provider settings - typically the same
   local model in a slower "thinking" mode, or a different model - WITHOUT seeing
   the first agent's answer, so it cannot simply agree with it;
3. reconciles the two opinions:
     - same level                -> confirmed;
     - reviewer higher           -> the level is RAISED to the reviewer's level;
     - reviewer lower            -> the higher (first) level is KEPT;
     - reviewer could not decide -> escalated.
   Any disagreement lowers confidence and sends the document to a person. The
   agent never lowers a classification on its own.

Both opinions stay in the report: `first_classification` / `first_confidence` hold
the first agent's result and `reviewer_result` holds the reviewer's verdict.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import Policy, Settings
from .decision import REVIEW_NONE, REVIEW_RECOMMENDED, REVIEW_REQUIRED
from .logging_utils import close_handler, setup_run_logging
from .pipeline import ClassificationPipeline, file_sha256, now_iso
from .providers.base import LLMProvider
from .records import DocumentRecord, ReviewerResult, RunReport
from .reports import write_reports
from .review import ReviewerInput, load_report
from .scanner import DiscoveredFile

log = logging.getLogger("docclass.pipeline")

RATIONALE_MAX_CHARS = 600


class ModelReviewer:
    """Independent reviewer that re-classifies the original document with its own model."""

    def __init__(self, settings: Settings, policy: Policy, provider: LLMProvider, *, reviewer_id: str = "docclass-reviewer", sleep=time.sleep):
        self.policy = policy
        self.provider = provider
        self.reviewer_id = reviewer_id
        self._pipeline = ClassificationPipeline(settings, policy, provider, sleep=sleep)

    def _result(self, verdict: str, rationale: str, proposed: str | None = None, confidence: int | None = None) -> ReviewerResult:
        if len(rationale) > RATIONALE_MAX_CHARS:
            rationale = rationale[: RATIONALE_MAX_CHARS - 3] + "..."
        return ReviewerResult(
            verdict=verdict,
            proposed_classification=proposed,
            reviewer_confidence=confidence,
            rationale=rationale,
            reviewer_id=self.reviewer_id,
            reviewer_model=self.provider.model_id,
            reviewed_at=now_iso(),
            policy_version=self.policy.version,
        )

    def review(self, item: ReviewerInput) -> ReviewerResult:
        path = item.document_path
        if not path.is_file():
            return self._result("escalate", "The original file is no longer at its recorded location, so it could not be re-read.")
        if item.expected_sha256:
            try:
                if file_sha256(path) != item.expected_sha256:
                    return self._result("escalate", "The file has changed since it was classified; it must be classified again before review.")
            except OSError as exc:
                return self._result("escalate", f"The file could not be read for review ({type(exc).__name__}).")
        stat = path.stat()
        f = DiscoveredFile(path=path, relative_path=item.record.relative_path, supported=True, size_bytes=stat.st_size, modified_ts=stat.st_mtime)
        second = self._pipeline.process_file(f)

        if second.classification == self.policy.undetermined_label or second.model_classification is None:
            reason = "; ".join(second.processing_errors) or "no model decision"
            return self._result("escalate", f"The reviewer could not reach its own decision ({reason}).", confidence=second.confidence)
        first = item.record.classification
        verdict = "accept" if second.classification == first else "dispute"
        return self._result(verdict, second.reasoning_summary, proposed=second.classification, confidence=second.confidence)


def reconcile(record: DocumentRecord, result: ReviewerResult, policy: Policy, on_disagreement: str = "raise") -> DocumentRecord:
    """Combine the first agent's result with the reviewer's verdict (never lowers the level).
    on_disagreement="flag" keeps the first level even when the reviewer's is higher, and only flags it."""
    record.first_classification = record.classification
    record.first_confidence = record.confidence
    first = record.classification
    proposed = result.proposed_classification
    reasons = list(record.review.reasons)
    floor_level = REVIEW_NONE

    if result.verdict == "accept":
        result.outcome = "confirmed"
    elif result.verdict == "escalate":
        result.outcome = "not_reviewed"
        floor_level = REVIEW_REQUIRED
        reasons.append(f"Reviewer agent could not review this document: {result.rationale}")
    elif proposed and policy.rank(proposed) > policy.rank(first) and on_disagreement == "flag":
        result.outcome = "higher_flagged"
        floor_level = REVIEW_RECOMMENDED
        reasons.append(f"The two agents disagreed: first agent {first}, reviewer {proposed}. The level was not changed; a person should decide.")
    elif proposed and policy.rank(proposed) > policy.rank(first):
        result.outcome = "raised"
        record.classification = proposed
        record.classification_basis = "reviewer_raised"
        record.reasoning_summary += f" [Raised from {first} to {proposed} by the reviewer agent, which rated it {proposed} on its own reading.]"
        floor_level = REVIEW_RECOMMENDED
        reasons.append(f"The two agents disagreed: first agent {first}, reviewer {proposed}. Raised to the higher level; a person should confirm.")
    else:
        result.outcome = "higher_kept"
        floor_level = REVIEW_RECOMMENDED
        reasons.append(f"The two agents disagreed: first agent {first}, reviewer {proposed}. The higher level ({first}) was kept; a person should confirm.")

    if result.verdict != "accept":
        impact = int(policy.adjustment("reviewer_disagreement", -15))
        record.confidence = max(0, min(100, record.confidence + impact))
        record.confidence_factors = list(record.confidence_factors) + [
            {"factor": "reviewer_disagreement", "impact": impact, "detail": f"reviewer verdict: {result.verdict}" + (f" ({proposed})" if proposed else "")}
        ]

    order = [REVIEW_NONE, REVIEW_RECOMMENDED, REVIEW_REQUIRED]
    by_confidence = (
        REVIEW_NONE if record.confidence >= policy.review.high_confidence_min
        else REVIEW_RECOMMENDED if record.confidence >= policy.review.review_recommended_min
        else REVIEW_REQUIRED
    )
    level = max(record.review.level, floor_level, by_confidence, key=order.index)
    record.review.level = level
    record.review.required = level == REVIEW_REQUIRED
    record.review.reasons = list(dict.fromkeys(reasons))
    record.confidence_band = {REVIEW_NONE: "high", REVIEW_RECOMMENDED: "moderate"}.get(level, "low")
    record.reviewer_result = result
    return record


def in_scope(record: DocumentRecord, policy: Policy, scope: str) -> bool:
    if record.reviewer_result is not None:
        return False  # already reviewed
    if record.classification == policy.undetermined_label or record.processing_status in {"unsupported", "not_classified"}:
        return False  # nothing to second-guess: the content could not be read
    if scope == "below_top" and record.classification == policy.level_names[-1]:
        return False  # already at the highest level - a reviewer can only confirm it
    return True


@dataclass
class ReviewSummary:
    reviewed: int = 0
    confirmed: int = 0
    raised: int = 0
    higher_flagged: int = 0
    higher_kept: int = 0
    not_reviewed: int = 0
    skipped: int = 0


def run_review(
    json_path: Path,
    settings: Settings,
    policy: Policy,
    provider: LLMProvider,
    *,
    scope: str = "below_top",
    on_disagreement: str | None = None,
    on_progress: Callable[[int, int, DocumentRecord], None] | None = None,
    sleep=time.sleep,
) -> tuple[RunReport, ReviewSummary]:
    """Review a published run in place: updates its JSON and CSV reports and appends to run.log."""
    json_path = Path(json_path)
    report = load_report(json_path)
    reviewer = ModelReviewer(settings, policy, provider, sleep=sleep)
    todo = [r for r in report.documents if in_scope(r, policy, scope)]
    summary = ReviewSummary(skipped=len(report.documents) - len(todo))
    handler = setup_run_logging(json_path.parent / "run.log", settings.log_level, reviewer._pipeline.engine)
    try:
        log.info("Reviewer agent: %d of %d document(s) in scope (%s), provider=%s", len(todo), len(report.documents), scope, provider.describe())
        for i, rec in enumerate(todo, start=1):
            item = ReviewerInput(rec, Path(rec.file_path), rec.file_hash_sha256, policy.source_path or Path(), rec.policy_version)
            try:
                result = reviewer.review(item)
            except Exception as exc:  # noqa: BLE001 - one failure must not stop the review
                log.exception("Reviewer failed on %s", rec.relative_path)
                result = reviewer._result("escalate", f"Reviewer error: {type(exc).__name__}")
            first = rec.classification
            reconcile(rec, result, policy, on_disagreement or settings.reviewer.on_disagreement)
            summary.reviewed += 1
            setattr(summary, result.outcome, getattr(summary, result.outcome) + 1)
            log.info("[review %d/%d] %s: first %s, reviewer %s -> %s (%s)", i, len(todo), rec.relative_path, first,
                     result.proposed_classification or "-", rec.classification, result.outcome)
            if on_progress:
                on_progress(i, len(todo), rec)
        pipeline = ClassificationPipeline(settings, policy, provider, sleep=sleep)
        report.summary = pipeline.summarize(report.documents)
        write_reports(report, json_path.parent)
        log.info("Reviewer agent finished: %d confirmed, %d raised, %d higher opinion flagged, %d higher level kept, %d escalated",
                 summary.confirmed, summary.raised, summary.higher_flagged, summary.higher_kept, summary.not_reviewed)
    finally:
        close_handler(handler)
    return report, summary
