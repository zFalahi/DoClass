"""Shared types for document text extraction.

Extractors only ever OPEN files for reading. They never write, rename, move or
delete anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # Compound File (legacy Office / encrypted OOXML)


class ExtractionStatus(str, Enum):
    FULL = "full"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class ExtractionError(Exception):
    """Document could not be read."""


class ProtectedDocumentError(ExtractionError):
    """Document is password-protected / encrypted."""


@dataclass
class Segment:
    """A labelled chunk of text. Labels are used as evidence references."""

    label: str
    text: str


@dataclass
class ExtractionResult:
    document_type: str
    status: ExtractionStatus
    segments: list[Segment] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    truncated: bool = False  # extraction stopped early because of a configured limit

    @property
    def text(self) -> str:
        return "\n".join(s.text for s in self.segments)

    @property
    def char_count(self) -> int:
        return sum(len(s.text) for s in self.segments)

    @property
    def has_text(self) -> bool:
        return any(s.text.strip() for s in self.segments)


def unavailable(document_type: str, reason: str, **kw) -> ExtractionResult:
    return ExtractionResult(document_type, ExtractionStatus.UNAVAILABLE, errors=[reason], **kw)


def finalize(
    document_type: str,
    segments: list[Segment],
    *,
    metadata: dict | None = None,
    warnings: list[str] | None = None,
    errors: list[str] | None = None,
    truncated: bool = False,
    partial_reasons: list[str] | None = None,
) -> ExtractionResult:
    """Decide the extraction status from what was collected."""
    segments = [s for s in segments if s.text and s.text.strip()]
    warnings = list(warnings or [])
    errors = list(errors or [])
    partial_reasons = list(partial_reasons or [])
    if not segments:
        reason = "No extractable text found"
        if partial_reasons:
            reason += f" ({'; '.join(partial_reasons)})"
        return ExtractionResult(
            document_type, ExtractionStatus.UNAVAILABLE, [], metadata or {}, warnings, errors + [reason], truncated
        )
    if truncated:
        partial_reasons.append("extraction stopped at a configured limit")
    status = ExtractionStatus.PARTIAL if (partial_reasons or errors) else ExtractionStatus.FULL
    return ExtractionResult(document_type, status, segments, metadata or {}, warnings + partial_reasons, errors, truncated)


def chunk_lines(lines: list[str], size: int, label: str) -> list[Segment]:
    """Group lines into segments labelled e.g. 'lines 1-50'."""
    out = []
    for start in range(0, len(lines), size):
        block = lines[start : start + size]
        out.append(Segment(f"{label} {start + 1}-{start + len(block)}", "\n".join(block)))
    return out


def is_ole_container(path: Path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(8) == OLE_MAGIC


def clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\x00", "").strip()
