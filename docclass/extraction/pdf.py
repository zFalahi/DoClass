"""PDF text extraction (pypdf). No OCR in the MVP: image-only pages are reported."""

from __future__ import annotations

import logging
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError

from ..config import Limits
from .base import ExtractionResult, ProtectedDocumentError, Segment, clean, finalize

DOC_TYPE = "PDF document"
logging.getLogger("pypdf").setLevel(logging.ERROR)


def _page_has_images(page) -> bool:
    try:
        resources = page.get("/Resources") or {}
        xobjects = resources.get("/XObject") or {}
        for ref in xobjects.values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Image":
                return True
    except Exception:  # noqa: BLE001 - best effort only
        return False
    return False


def extract_pdf(path: Path, limits: Limits) -> ExtractionResult:
    with open(path, "rb") as fh:
        try:
            reader = PdfReader(fh)
        except PdfReadError as exc:
            raise PdfReadError(f"Unreadable PDF: {exc}") from exc

        if reader.is_encrypted:
            try:
                # Many PDFs are "encrypted" with an empty user password (permissions only).
                if not reader.decrypt(""):
                    raise ProtectedDocumentError("PDF is password-protected")
            except (FileNotDecryptedError, NotImplementedError, PdfReadError) as exc:
                raise ProtectedDocumentError(f"PDF is password-protected or uses unsupported encryption ({type(exc).__name__})") from exc

        metadata: dict = {}
        try:
            info = reader.metadata or {}
            for key in ("/Title", "/Author", "/Subject", "/Creator", "/Producer", "/CreationDate", "/ModDate"):
                if info.get(key):
                    metadata[key.strip("/").lower()] = clean(info.get(key))[:200]
        except Exception:  # noqa: BLE001
            pass

        total = len(reader.pages)
        metadata["page_count"] = total
        to_read = min(total, limits.max_pages)
        segments: list[Segment] = []
        errors: list[str] = []
        image_only_pages: list[int] = []
        chars = 0
        truncated = to_read < total

        for i in range(to_read):
            page = reader.pages[i]
            try:
                text = page.extract_text() or ""
            except Exception as exc:  # noqa: BLE001 - one bad page must not stop the document
                errors.append(f"page {i + 1}: text extraction failed ({type(exc).__name__})")
                continue
            if text.strip():
                segments.append(Segment(f"page {i + 1}", text))
                chars += len(text)
                if chars >= limits.max_extracted_chars:
                    truncated = truncated or i + 1 < total
                    break
            elif _page_has_images(page):
                image_only_pages.append(i + 1)

    partial = []
    if image_only_pages:
        partial.append(
            f"{len(image_only_pages)} page(s) contain images but no text layer "
            f"(possibly scanned; OCR not enabled): {image_only_pages[:10]}"
        )
    if truncated:
        metadata["pages_read"] = len(segments)
    return finalize(DOC_TYPE, segments, metadata=metadata, errors=errors, truncated=truncated, partial_reasons=partial)
