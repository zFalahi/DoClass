"""Report generator: classification_results.csv and classification_results.json.

Reports never contain full document text, credentials or other secret values:
every free-text field is redacted upstream, and only short excerpts are kept.
Output must live outside the input folder so reports are never re-classified.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

from .records import RunReport

CSV_NAME = "classification_results.csv"
JSON_NAME = "classification_results.json"

CSV_COLUMNS = [
    "Filename",
    "File path",
    "Document type",
    "Classification",
    "Confidence",
    "Reasoning summary",
    "Policy rules triggered",
    "Extraction status",
    "Review required",
    "Processing status",
    "Classification timestamp",
    "Source",
]
REASONING_MAX_CHARS = 600


class OutputLocationError(Exception):
    pass


def ensure_output_outside_input(output_dir: Path, input_dir: Path) -> None:
    out, inp = output_dir.resolve(), input_dir.resolve()
    if out == inp or inp in out.parents:
        raise OutputLocationError(
            f"Output folder {out} is inside the input folder {inp}. Choose an output folder outside the "
            "documents being classified so reports are never classified themselves."
        )


def _csv_safe(value) -> str:
    """Prevent spreadsheet formula injection (CSV injection)."""
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ")
    if text and text[0] in "=+-@\t":
        text = "'" + text
    return text


def _atomic_write(path: Path, write_fn) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        write_fn(fh)
    os.replace(tmp, path)


def _source_text(source: dict | None) -> str:
    """One readable line for the CSV, e.g. 'Email from a@b.com | Q3 figures | 2026-12-06T10:15:02+04:00'."""
    if not source:
        return ""
    if source.get("type") == "email":
        return " | ".join(str(x) for x in (f"Email from {source.get('from', '?')}", source.get("subject", ""), source.get("received_at", "")) if x)
    return str(source.get("type", ""))


def write_reports(report: RunReport, output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path, json_path = output_dir / CSV_NAME, output_dir / JSON_NAME

    def write_csv(fh):
        # UTF-8 BOM so Excel opens non-ASCII names correctly.
        fh.write("﻿")
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for d in report.documents:
            reasoning = d.reasoning_summary
            if len(reasoning) > REASONING_MAX_CHARS:
                reasoning = reasoning[: REASONING_MAX_CHARS - 3] + "..."
            writer.writerow(
                [
                    _csv_safe(v)
                    for v in (
                        d.filename,
                        d.file_path,
                        d.document_type,
                        d.classification,
                        d.confidence,
                        reasoning,
                        "; ".join(d.policy_rules_triggered),
                        d.extraction.status + (" (truncated for analysis)" if d.extraction.truncated_for_analysis else ""),
                        d.review.level.upper() if d.review.level != "none" else "NO",
                        d.processing_status,
                        d.classified_at,
                        _source_text(d.source),
                    )
                ]
            )

    def write_json(fh):
        json.dump(report.model_dump(mode="json"), fh, indent=2, ensure_ascii=False)

    _atomic_write(csv_path, write_csv)
    _atomic_write(json_path, write_json)
    return csv_path, json_path
