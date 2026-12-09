"""Document text extraction. Use :func:`extract_document` for any supported file."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Callable

from ..config import Limits
from ..textnorm import clean_text
from .base import (
    ExtractionError,
    ExtractionResult,
    ExtractionStatus,
    ProtectedDocumentError,
    Segment,
    unavailable,
)
from .office import extract_docx, extract_pptx, extract_xlsx
from .pdf import extract_pdf
from .text import extract_csv, extract_txt

Extractor = Callable[[Path, Limits], ExtractionResult]

EXTRACTORS: dict[str, tuple[str, Extractor]] = {
    ".pdf": ("PDF document", extract_pdf),
    ".docx": ("Word document", extract_docx),
    ".xlsx": ("Excel workbook", extract_xlsx),
    ".pptx": ("PowerPoint presentation", extract_pptx),
    ".txt": ("Plain text file", extract_txt),
    ".csv": ("CSV file", extract_csv),
}

SUPPORTED_EXTENSIONS = frozenset(EXTRACTORS)


def document_type_for(path: Path) -> str:
    entry = EXTRACTORS.get(path.suffix.lower())
    return entry[0] if entry else f"Unsupported ({path.suffix.lower() or 'no extension'})"


def _clean(result: ExtractionResult) -> ExtractionResult:
    """Turn PDF presentation-form glyphs into ordinary letters and drop invisible
    direction marks (Arabic and other right-to-left text); other text is unchanged."""
    for seg in result.segments:
        seg.text = clean_text(seg.text)
    for key, value in list(result.metadata.items()):
        if isinstance(value, str):
            result.metadata[key] = clean_text(value)
    return result


def extract_document(path: Path, limits: Limits) -> ExtractionResult:
    """Extract text from a file. Never raises for document problems: failures
    are returned as an UNAVAILABLE result with the reason recorded."""
    entry = EXTRACTORS.get(path.suffix.lower())
    if entry is None:
        return unavailable(document_type_for(path), "Unsupported file format")
    doc_type, extractor = entry
    try:
        size = path.stat().st_size
    except OSError as exc:
        return unavailable(doc_type, f"Cannot access file ({type(exc).__name__})")
    if size == 0:
        return unavailable(doc_type, "File is empty")
    if size > limits.max_file_size_bytes:
        return unavailable(
            doc_type,
            f"File size {size / 1048576:.1f} MB exceeds the configured limit of {limits.max_file_size_mb} MB",
        )
    try:
        return _clean(extractor(path, limits))
    except ProtectedDocumentError as exc:
        result = unavailable(doc_type, str(exc))
        result.metadata["password_protected"] = True
        return result
    except zipfile.BadZipFile:
        return unavailable(doc_type, "File is corrupted or not a valid Office Open XML package")
    except PermissionError:
        return unavailable(doc_type, "Permission denied (file may be open/locked by another program)")
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the batch
        # Only the exception type and a short message: never document content.
        message = str(exc).splitlines()[0][:200] if str(exc) else ""
        return unavailable(doc_type, f"Extraction failed: {type(exc).__name__}{': ' + message if message else ''}")


__all__ = [
    "ExtractionError",
    "ExtractionResult",
    "ExtractionStatus",
    "ProtectedDocumentError",
    "Segment",
    "SUPPORTED_EXTENSIONS",
    "document_type_for",
    "extract_document",
]
