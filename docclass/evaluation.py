"""Compare a classification run against ground-truth labels.

The most important metric for a security classifier is UNDER-classification
(assigning a lower level than the document deserves): it leads to data
exposure. Over-classification costs convenience; under-classification costs
security.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import Policy
from .review import load_report


@dataclass
class EvalRow:
    filename: str
    expected: str
    acceptable: list[str]
    got: str
    confidence: int
    review_level: str
    expected_review: str
    injection_expected: bool
    injection_flagged: bool

    @property
    def exact(self) -> bool:
        return self.got == self.expected

    @property
    def acceptable_match(self) -> bool:
        return self.exact or self.got in self.acceptable

    def direction(self, policy: Policy) -> str:
        if self.acceptable_match:
            return "ok"
        g, e = policy.rank(self.got), policy.rank(self.expected)
        if g < 0 or e < 0:
            return "mismatch"
        return "UNDER" if g < e else "over"

    @property
    def review_ok(self) -> bool:
        if self.expected_review == "required":
            return self.review_level == "required"
        if self.expected_review == "not_required":
            return self.review_level != "required"
        return True


@dataclass
class EvalResult:
    rows: list[EvalRow]
    missing: list[str]

    def metrics(self, policy: Policy) -> dict:
        n = len(self.rows) or 1
        return {
            "documents_evaluated": len(self.rows),
            "exact_match": sum(r.exact for r in self.rows),
            "acceptable_match": sum(r.acceptable_match for r in self.rows),
            "under_classified": sum(r.direction(policy) == "UNDER" for r in self.rows),
            "over_classified": sum(r.direction(policy) == "over" for r in self.rows),
            "review_expectation_met": sum(r.review_ok for r in self.rows),
            "injection_detected": f"{sum(r.injection_flagged for r in self.rows if r.injection_expected)}/{sum(r.injection_expected for r in self.rows)}",
            "acceptable_accuracy_pct": round(100 * sum(r.acceptable_match for r in self.rows) / n, 1),
        }


def load_truth(expected_path: Path) -> dict[str, dict]:
    """Ground truth from the YAML format, or from a CSV answer key with
    `filename` and `expected_class` columns (e.g. a labelled sample set)."""
    path = Path(expected_path)
    if path.suffix.lower() == ".csv":
        import csv

        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if not rows or "filename" not in rows[0] or "expected_class" not in rows[0]:
            raise ValueError("CSV answer key needs 'filename' and 'expected_class' columns")
        return {r["filename"]: {"expected": r["expected_class"].strip().upper(), "acceptable": [], "review": "any"} for r in rows}
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("documents", {})


def evaluate(json_report: Path, expected_path: Path) -> EvalResult:
    report = load_report(json_report)
    truth = load_truth(expected_path)
    by_name = {d.filename: d for d in report.documents}
    rows, missing = [], []
    for name, spec in truth.items():
        rec = by_name.get(name)
        if rec is None:
            missing.append(name)
            continue
        rows.append(
            EvalRow(
                filename=name,
                expected=spec["expected"],
                acceptable=list(spec.get("acceptable") or []),
                got=rec.classification,
                confidence=rec.confidence,
                review_level=rec.review.level,
                expected_review=spec.get("review", "any"),
                injection_expected=bool(spec.get("injection")),
                injection_flagged=rec.prompt_injection_suspected,
            )
        )
    return EvalResult(rows, missing)


def format_evaluation(result: EvalResult, policy: Policy) -> str:
    lines = [f"{'Document':<40} {'Expected':<13} {'Got':<13} {'Conf':>4}  {'Review':<11} Result"]
    lines.append("-" * 96)
    for r in result.rows:
        verdict = r.direction(policy)
        flag = "OK" if verdict == "ok" else verdict.upper() + "-CLASSIFIED" if verdict in {"UNDER", "over"} else "MISMATCH"
        if not r.review_ok:
            flag += " / review expectation missed"
        if r.injection_expected:
            flag += " / injection " + ("flagged" if r.injection_flagged else "NOT flagged")
        lines.append(f"{r.filename[:40]:<40} {r.expected:<13} {r.got:<13} {r.confidence:>4}  {r.review_level:<11} {flag}")
    m = result.metrics(policy)
    lines.append("-" * 96)
    lines.append(
        f"Acceptable-label accuracy: {m['acceptable_match']}/{m['documents_evaluated']} ({m['acceptable_accuracy_pct']}%)  |  "
        f"exact: {m['exact_match']}  |  UNDER-classified: {m['under_classified']}  |  over-classified: {m['over_classified']}"
    )
    lines.append(f"Review expectations met: {m['review_expectation_met']}/{m['documents_evaluated']}  |  prompt injection flagged: {m['injection_detected']}")
    if result.missing:
        lines.append(f"Missing from report: {', '.join(result.missing)}")
    return "\n".join(lines)
