"""OCR fallback for scanned PDFs.

The Tesseract binary is faked (CI/dev machines may not have it), but
page rendering (pypdfium2) runs for real against generated PDFs:
image-only "scanned" PDFs via Pillow, text PDFs hand-crafted below.
"""
import uuid

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfWriter

from backend.app.config import get_settings
from backend.app.services import ocr
from backend.app.services.parsing import ParseError, parse_file

OCR_TEXT = "The scanned quoril vault combination is PLUM-OCR-42 and this page was read by OCR."


def _scanned_pdf(path, pages=1):
    # Unique tag per file: two tests upload scanned PDFs into the shared
    # library, and identical bytes would trip duplicate detection (409)
    # whenever Pillow's PDF timestamps land in the same second.
    tag = uuid.uuid4().hex[:8]
    images = []
    for i in range(pages):
        img = Image.new("RGB", (850, 1100), "white")
        ImageDraw.Draw(img).text((80, 80), f"Scanned page {i + 1} with printed words {tag}", fill="black")
        images.append(img)
    images[0].save(path, "PDF", resolution=100.0, save_all=True, append_images=images[1:])
    return path


def _text_pdf(path, text="This is a normal typed PDF page with plenty of extractable text on it."):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    path.write_bytes(bytes(out))
    return path


def _fake_tesseract(monkeypatch, text=OCR_TEXT):
    """Pretend Tesseract is installed; record every OCR call."""
    calls = []

    def fake_run(exe, png, language, dpi):
        assert png.startswith(b"\x89PNG")  # a real rendered page image
        calls.append({"exe": exe, "language": language, "dpi": dpi})
        return text

    monkeypatch.setattr(ocr, "find_tesseract", lambda configured="": "/fake/tesseract")
    monkeypatch.setattr(ocr, "_run_tesseract", fake_run)
    return calls


def test_scanned_pdf_triggers_ocr_and_returns_text(tmp_path, monkeypatch):
    calls = _fake_tesseract(monkeypatch)
    started = []
    pages = parse_file(_scanned_pdf(tmp_path / "scan.pdf"), on_ocr_start=started.append)
    assert [p.number for p in pages] == [1]
    assert OCR_TEXT in pages[0].text
    assert len(calls) == 1 and calls[0]["language"] == "eng" and calls[0]["dpi"] == 200
    assert started == [1]  # ingestion can show the "ocr" status


def test_text_pdf_never_calls_ocr(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("OCR must not run for a text PDF")

    monkeypatch.setattr(ocr, "ocr_pdf_pages", boom)
    started = []
    pages = parse_file(_text_pdf(tmp_path / "typed.pdf"), on_ocr_start=started.append)
    assert "normal typed PDF" in pages[0].text
    assert started == []


def test_mixed_pdf_ocrs_only_scanned_pages(tmp_path, monkeypatch):
    calls = _fake_tesseract(monkeypatch)
    writer = PdfWriter()
    writer.append(str(_text_pdf(tmp_path / "typed.pdf")))
    writer.append(str(_scanned_pdf(tmp_path / "scan.pdf")))
    mixed = tmp_path / "mixed.pdf"
    with open(mixed, "wb") as fh:
        writer.write(fh)
    pages = parse_file(mixed)
    assert [p.number for p in pages] == [1, 2]
    assert "normal typed PDF" in pages[0].text
    assert OCR_TEXT in pages[1].text
    assert len(calls) == 1  # only the scanned page was OCR'd


def test_missing_tesseract_gives_friendly_install_error(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "find_tesseract", lambda configured="": None)
    with pytest.raises(ParseError) as excinfo:
        parse_file(_scanned_pdf(tmp_path / "scan.pdf"))
    message = str(excinfo.value)
    assert "winget install -e --id UB-Mannheim.TesseractOCR" in message
    assert "apt install tesseract-ocr" in message


def test_text_pdf_still_indexes_when_tesseract_missing(tmp_path, monkeypatch):
    # Mixed doc, no Tesseract: text pages index, scanned page skipped —
    # a previously-working upload must never start failing.
    monkeypatch.setattr(ocr, "find_tesseract", lambda configured="": None)
    writer = PdfWriter()
    writer.append(str(_text_pdf(tmp_path / "typed.pdf")))
    writer.append(str(_scanned_pdf(tmp_path / "scan.pdf")))
    mixed = tmp_path / "mixed.pdf"
    with open(mixed, "wb") as fh:
        writer.write(fh)
    pages = parse_file(mixed)
    assert [p.number for p in pages] == [1]
    assert "normal typed PDF" in pages[0].text


def test_page_cap_refuses_huge_scan_before_ocr(tmp_path, monkeypatch):
    calls = _fake_tesseract(monkeypatch)
    monkeypatch.setattr(get_settings(), "OCR_MAX_PAGES", 2)
    with pytest.raises(ParseError) as excinfo:
        parse_file(_scanned_pdf(tmp_path / "big-scan.pdf", pages=3))
    assert "OCR_MAX_PAGES" in str(excinfo.value)
    assert calls == []  # refused up front, no OCR work done


def test_ocr_disabled_scanned_pdf_explains_itself(tmp_path, monkeypatch):
    _fake_tesseract(monkeypatch)
    monkeypatch.setattr(get_settings(), "OCR_ENABLED", False)
    with pytest.raises(ParseError) as excinfo:
        parse_file(_scanned_pdf(tmp_path / "scan.pdf"))
    assert "OCR_ENABLED=false" in str(excinfo.value)


def test_ocr_finding_no_text_fails_clearly(tmp_path, monkeypatch):
    _fake_tesseract(monkeypatch, text="   \n  ")
    with pytest.raises(ParseError) as excinfo:
        parse_file(_scanned_pdf(tmp_path / "blank-scan.pdf"))
    assert "no readable text" in str(excinfo.value)


def test_scanned_upload_indexes_ocr_text_end_to_end(client, admin_headers, tmp_path, monkeypatch):
    _fake_tesseract(monkeypatch)
    scan = _scanned_pdf(tmp_path / "scan.pdf")
    name = f"scan-{uuid.uuid4().hex[:8]}.pdf"
    r = client.post("/api/documents", headers=admin_headers,
                    files={"files": (name, scan.read_bytes())})
    assert r.status_code == 202, r.text
    doc = r.json()[0]
    # Ingestion runs synchronously in tests.
    detail = client.get(f"/api/documents/{doc['id']}/detail", headers=admin_headers).json()
    assert detail["status"] == "indexed", detail
    assert detail["chunk_count"] >= 1
    assert any(OCR_TEXT in c["text"] for c in detail["chunks"])


def test_scanned_upload_without_tesseract_fails_with_hint(client, admin_headers, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "find_tesseract", lambda configured="": None)
    scan = _scanned_pdf(tmp_path / "scan.pdf")
    name = f"scan-{uuid.uuid4().hex[:8]}.pdf"
    r = client.post("/api/documents", headers=admin_headers,
                    files={"files": (name, scan.read_bytes())})
    assert r.status_code == 202, r.text
    doc = client.get(f"/api/documents/{r.json()[0]['id']}", headers=admin_headers).json()
    assert doc["status"] == "failed"
    assert "UB-Mannheim.TesseractOCR" in doc["error_message"]
