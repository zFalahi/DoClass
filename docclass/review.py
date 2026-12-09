"""Interface for a FUTURE independent reviewer agent (not implemented in the MVP).

The reviewer is intentionally decoupled from the classifier: it consumes only
the published JSON report, the original file and the policy file - never the
classifier's internal objects or prompts - so it can use a different model,
provider, or team, and can be run later or on a schedule.

Flow:
    queue = build_review_queue(json_report)        # what needs a second look
    for item in queue:
        result = my_reviewer.review(item)           # accept | dispute | escalate
    attach_reviewer_results(json_report, results)  # fills `reviewer_result`

A reviewer should re-read the original document itself (its integrity can be
checked with `file_hash_sha256`) instead of trusting the classifier's evidence.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from .records import DocumentRecord, ReviewerResult, RunReport


@dataclass(frozen=True)
class ReviewerInput:
    record: DocumentRecord          # classification, confidence factors, evidence, rules
    document_path: Path             # original file (read-only)
    expected_sha256: str | None     # to detect that the file changed since classification
    policy_path: Path               # policy the reviewer must apply
    policy_version: str


@runtime_checkable
class ReviewerAgent(Protocol):
    reviewer_id: str

    def review(self, item: ReviewerInput) -> ReviewerResult:
        """Independently examine the document, the assigned classification,
        the evidence, the confidence assessment and the policy. Return
        accept / dispute (with proposed_classification) / escalate."""
        ...


def load_report(json_path: Path) -> RunReport:
    return RunReport.model_validate_json(Path(json_path).read_text(encoding="utf-8"))


def build_review_queue(json_path: Path, policy_path: Path, *, include_recommended: bool = True, all_documents: bool = False) -> list[ReviewerInput]:
    report = load_report(json_path)
    items = []
    for rec in report.documents:
        wanted = all_documents or rec.review.required or (include_recommended and rec.review.level == "recommended")
        if wanted and rec.reviewer_result is None:
            items.append(ReviewerInput(rec, Path(rec.file_path), rec.file_hash_sha256, Path(policy_path), rec.policy_version))
    return items


def attach_reviewer_results(json_path: Path, results: dict[str, ReviewerResult]) -> RunReport:
    """Write reviewer verdicts (keyed by document_id) into the JSON report.
    The classifier's own fields are never modified."""
    report = load_report(json_path)
    for rec in report.documents:
        if rec.document_id in results:
            rec.reviewer_result = results[rec.document_id]
    tmp = Path(json_path).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, json_path)
    return report
