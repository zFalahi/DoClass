"""Microsoft Office (OOXML) extraction: .docx, .xlsx, .pptx."""

from __future__ import annotations

from pathlib import Path

import docx
import openpyxl
from docx.table import Table
from docx.text.paragraph import Paragraph
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from ..config import Limits
from .base import ExtractionResult, ProtectedDocumentError, Segment, clean, finalize, is_ole_container

BLOCKS_PER_SEGMENT = 40
ROWS_PER_SEGMENT = 200


def _check_not_encrypted(path: Path, kind: str) -> None:
    # Password-protected OOXML files are stored inside an OLE compound file.
    if is_ole_container(path):
        raise ProtectedDocumentError(
            f"{kind} is password-protected/encrypted, or is a legacy binary format saved with an OOXML extension"
        )


def _core_props(props) -> dict:
    out = {}
    for attr in ("title", "subject", "author", "creator", "last_modified_by", "keywords", "category", "created", "modified"):
        value = getattr(props, attr, None)
        if value:
            out[attr] = clean(value)[:200]
    return out


def _row_text(cells) -> str:
    values, prev = [], None
    for c in cells:
        text = clean(c)
        if text and text != prev:  # merged cells repeat their text
            values.append(text)
        prev = text
    return " | ".join(values)


# --------------------------------------------------------------------------- DOCX


def extract_docx(path: Path, limits: Limits) -> ExtractionResult:
    _check_not_encrypted(path, "Word document")
    document = docx.Document(str(path))
    segments: list[Segment] = []
    para_buf: list[str] = []
    para_start = para_no = table_no = 0
    chars = 0
    truncated = False

    def flush():
        nonlocal para_buf, para_start
        if para_buf:
            segments.append(Segment(f"paragraphs {para_start}-{para_no}", "\n".join(para_buf)))
        para_buf = []

    for block in document.iter_inner_content():
        if chars >= limits.max_extracted_chars:
            truncated = True
            break
        if isinstance(block, Paragraph):
            text = clean(block.text)
            if not text:
                continue
            para_no += 1
            if not para_buf:
                para_start = para_no
            para_buf.append(text)
            chars += len(text)
            if len(para_buf) >= BLOCKS_PER_SEGMENT:
                flush()
        elif isinstance(block, Table):
            flush()
            table_no += 1
            rows = [_row_text(cell.text for cell in row.cells) for row in block.rows]
            text = "\n".join(r for r in rows if r)
            chars += len(text)
            segments.append(Segment(f"table {table_no}", text))
    flush()

    hf: list[str] = []
    for section in document.sections:
        for part in (section.header, section.footer):
            try:
                hf.extend(clean(p.text) for p in part.paragraphs if clean(p.text))
                for t in part.tables:
                    hf.extend(_row_text(c.text for c in row.cells) for row in t.rows)
            except Exception:  # noqa: BLE001
                continue
    if hf:
        segments.append(Segment("header/footer", "\n".join(dict.fromkeys(hf))))

    return finalize("Word document", segments, metadata=_core_props(document.core_properties), truncated=truncated)


# --------------------------------------------------------------------------- XLSX


def extract_xlsx(path: Path, limits: Limits) -> ExtractionResult:
    _check_not_encrypted(path, "Excel workbook")
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    segments: list[Segment] = []
    warnings: list[str] = []
    truncated = False
    chars = 0
    try:
        metadata = _core_props(wb.properties)
        metadata["sheets"] = wb.sheetnames
        for ws in wb.worksheets:
            state = getattr(ws, "sheet_state", "visible")
            if state != "visible":
                warnings.append(f"sheet '{ws.title}' is {state}; its content was included")
            rows: list[str] = []
            start = 1
            for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if idx > limits.max_rows_per_sheet or chars >= limits.max_extracted_chars:
                    truncated = True
                    break
                text = _row_text(v for v in row if v is not None)
                if text:
                    rows.append(text)
                    chars += len(text)
                if len(rows) >= ROWS_PER_SEGMENT:
                    segments.append(Segment(f"sheet '{ws.title}' rows {start}-{idx}", "\n".join(rows)))
                    rows, start = [], idx + 1
            if rows:
                segments.append(Segment(f"sheet '{ws.title}' rows {start}-{idx}", "\n".join(rows)))
    finally:
        wb.close()
    return finalize("Excel workbook", segments, metadata=metadata, warnings=warnings, truncated=truncated)


# --------------------------------------------------------------------------- PPTX


def _shape_texts(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shape_texts(shape.shapes)
            continue
        if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            text = clean(shape.text_frame.text)
            if text:
                yield text
        if getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                text = _row_text(cell.text for cell in row.cells)
                if text:
                    yield text


def extract_pptx(path: Path, limits: Limits) -> ExtractionResult:
    _check_not_encrypted(path, "PowerPoint presentation")
    prs = Presentation(str(path))
    segments: list[Segment] = []
    chars = 0
    truncated = False
    slides = list(prs.slides)
    for no, slide in enumerate(slides, start=1):
        if chars >= limits.max_extracted_chars:
            truncated = True
            break
        text = "\n".join(_shape_texts(slide.shapes))
        if text:
            segments.append(Segment(f"slide {no}", text))
            chars += len(text)
        if slide.has_notes_slide:
            notes = clean(slide.notes_slide.notes_text_frame.text) if slide.notes_slide.notes_text_frame else ""
            if notes:
                segments.append(Segment(f"slide {no} notes", notes))
                chars += len(notes)
    metadata = _core_props(prs.core_properties)
    metadata["slide_count"] = len(slides)
    return finalize("PowerPoint presentation", segments, metadata=metadata, truncated=truncated)
