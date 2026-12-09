from __future__ import annotations

from dataclasses import replace

from docclass.config import Limits
from docclass.extraction import ExtractionStatus, extract_document
from docclass.samples import build_pdf

LIMITS = Limits()


def test_docx_paragraphs_tables_and_header(samples_dir):
    r = extract_document(samples_dir / "incident_report_draft_INC-2291.docx", LIMITS)
    assert r.status == ExtractionStatus.FULL
    assert "lateral movement" in r.text
    assert any(s.label == "header/footer" and "CONFIDENTIAL" in s.text for s in r.segments)
    assert r.metadata.get("author") == "Northwind Analytics"


def test_xlsx_includes_hidden_sheet_and_labels(samples_dir):
    r = extract_document(samples_dir / "employee_salary_review_2026.xlsx", LIMITS)
    assert r.status == ExtractionStatus.FULL
    labels = [s.label for s in r.segments]
    assert any(label.startswith("sheet 'Salary Review 2026'") for label in labels)
    assert any(label.startswith("sheet 'HR notes'") for label in labels)
    assert "performance improvement plan" in r.text
    assert any("hidden" in w for w in r.warnings)


def test_pptx_slides_tables_and_notes(samples_dir):
    r = extract_document(samples_dir / "q1_2027_financial_outlook.pptx", LIMITS)
    assert r.status == ExtractionStatus.FULL
    labels = [s.label for s in r.segments]
    assert "slide 2" in labels and "slide 2 notes" in labels
    assert "EBITDA" in r.text and "Not yet disclosed" in r.text


def test_pdf_text_per_page(samples_dir):
    r = extract_document(samples_dir / "it_onboarding_procedure.pdf", LIMITS)
    assert r.status == ExtractionStatus.FULL
    assert [s.label for s in r.segments] == ["page 1", "page 2"]
    assert "multi-factor authentication" in r.text
    assert r.metadata["page_count"] == 2


def test_csv_rows(samples_dir):
    r = extract_document(samples_dir / "customer_payment_records.csv", LIMITS)
    assert r.status == ExtractionStatus.FULL
    assert r.segments[0].label.startswith("rows 1-")
    assert "Maria Gonzales" in r.text


def test_password_protected_pdf_is_unavailable(samples_dir):
    r = extract_document(samples_dir / "board_minutes_protected.pdf", LIMITS)
    assert r.status == ExtractionStatus.UNAVAILABLE
    assert "password" in r.errors[0].lower()
    assert r.metadata.get("password_protected") is True


def test_scanned_pdf_without_text_is_unavailable(samples_dir):
    r = extract_document(samples_dir / "scanned_signed_contract.pdf", LIMITS)
    assert r.status == ExtractionStatus.UNAVAILABLE
    assert "scanned" in r.errors[0].lower()


def test_partly_scanned_pdf_is_partial(tmp_path):
    import io

    from pypdf import PdfReader, PdfWriter

    # 2-page PDF: one page with a text layer + one image-only ("scanned") page
    writer = PdfWriter()
    for blob in (build_pdf([["Visible text page"]]), build_pdf([[]], image_only=True)):
        for page in PdfReader(io.BytesIO(blob)).pages:
            writer.add_page(page)
    mixed = tmp_path / "mixed.pdf"
    with open(mixed, "wb") as fh:
        writer.write(fh)
    r = extract_document(mixed, LIMITS)
    assert r.status == ExtractionStatus.PARTIAL
    assert any("no text layer" in w for w in r.warnings)


def test_corrupted_office_file(samples_dir):
    r = extract_document(samples_dir / "corrupted_quarterly_report.docx", LIMITS)
    assert r.status == ExtractionStatus.UNAVAILABLE
    assert "corrupted" in r.errors[0].lower()


def test_unsupported_format(samples_dir):
    r = extract_document(samples_dir / "architecture_diagram.png", LIMITS)
    assert r.status == ExtractionStatus.UNAVAILABLE
    assert r.errors == ["Unsupported file format"]


def test_encrypted_ooxml_detected(tmp_path):
    p = tmp_path / "locked.xlsx"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
    r = extract_document(p, LIMITS)
    assert r.status == ExtractionStatus.UNAVAILABLE
    assert "password-protected" in r.errors[0]


def test_file_size_limit(tmp_path):
    p = tmp_path / "big.txt"
    p.write_text("x" * 3000)
    r = extract_document(p, replace(LIMITS, max_file_size_mb=0.001))
    assert r.status == ExtractionStatus.UNAVAILABLE
    assert "exceeds the configured limit" in r.errors[0]


def test_text_truncation_marks_partial(tmp_path):
    p = tmp_path / "long.txt"
    p.write_text("line of text\n" * 2000)
    r = extract_document(p, replace(LIMITS, max_extracted_chars=1000))
    assert r.status == ExtractionStatus.PARTIAL and r.truncated


def test_cp1252_and_binary_text(tmp_path):
    p = tmp_path / "legacy.txt"
    p.write_bytes("Caf\xe9 men\xfc".encode("cp1252"))
    r = extract_document(p, LIMITS)
    assert "Café" in r.text and any("cp1252" in w for w in r.warnings)
    b = tmp_path / "binary.txt"
    b.write_bytes(b"\x00\x01\x02binary")
    assert extract_document(b, LIMITS).status == ExtractionStatus.UNAVAILABLE


def test_empty_file(tmp_path):
    p = tmp_path / "empty.docx"
    p.write_bytes(b"")
    assert extract_document(p, LIMITS).errors == ["File is empty"]
