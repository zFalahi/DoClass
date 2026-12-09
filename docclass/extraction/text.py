"""Plain text and CSV extraction."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..config import Limits
from .base import ExtractionResult, Segment, chunk_lines, finalize, unavailable

LINES_PER_SEGMENT = 50
ROWS_PER_SEGMENT = 100


def _read_text(path: Path, limits: Limits) -> tuple[str, list[str], bool]:
    """Decode a text file. Returns (text, warnings, truncated)."""
    with open(path, "rb") as fh:
        raw = fh.read(limits.max_extracted_chars * 4 + 4)
    truncated = path.stat().st_size > len(raw)
    warnings: list[str] = []

    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    else:
        if b"\x00" in raw[:8192]:
            raise ValueError("File appears to be binary, not text")
        for enc in ("utf-8-sig", "cp1252"):
            try:
                text = raw.decode(enc)
                if enc != "utf-8-sig":
                    warnings.append(f"decoded as {enc}")
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("latin-1")
            warnings.append("decoded as latin-1 (encoding uncertain)")
    if len(text) > limits.max_extracted_chars:
        text, truncated = text[: limits.max_extracted_chars], True
    return text, warnings, truncated


def extract_txt(path: Path, limits: Limits) -> ExtractionResult:
    try:
        text, warnings, truncated = _read_text(path, limits)
    except ValueError as exc:
        return unavailable("Plain text file", str(exc))
    segments = chunk_lines(text.splitlines(), LINES_PER_SEGMENT, "lines")
    return finalize("Plain text file", segments, warnings=warnings, truncated=truncated)


def extract_csv(path: Path, limits: Limits) -> ExtractionResult:
    try:
        text, warnings, truncated = _read_text(path, limits)
    except ValueError as exc:
        return unavailable("CSV file", str(exc))
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows: list[str] = []
    try:
        for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
            if i >= limits.max_rows_per_sheet:
                truncated = True
                break
            rows.append(" | ".join(c.strip() for c in row if c and c.strip()))
    except csv.Error as exc:
        warnings.append(f"CSV parsing failed ({exc}); treated as plain text")
        rows = text.splitlines()
    segments = chunk_lines(rows, ROWS_PER_SEGMENT, "rows")
    return finalize("CSV file", segments, metadata={"row_count": len(rows)}, warnings=warnings, truncated=truncated)
