"""Extract text from uploaded files, page by page.

PDFs: text is extracted per page with pypdf. Pages with (near-)no
extractable text — scanned/image-only pages — fall back to OCR
(Tesseract, see services/ocr.py) when OCR_ENABLED. This is per page, so
a mixed PDF (typed pages + scanned appendix) OCRs only the scanned
pages, and a normal text PDF never touches OCR at all.
"""
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

log = logging.getLogger(__name__)

# A page with fewer stripped characters than this is treated as scanned.
# Real typed pages have hundreds; scanned pages extract "" (or a stray
# page-number/header from an embedded OCR layer). 20 keeps a page that
# only says e.g. "Chapter 3" (9 chars) on the OCR path too — OCR of a
# near-empty page is cheap and can only add text.
MIN_PAGE_TEXT_CHARS = 20


class ParseError(Exception):
    pass


@dataclass
class Page:
    number: int
    text: str


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    raise ParseError("Could not decode text file")


def _parse_pdf(path: Path, on_ocr_start: Optional[Callable[[int], None]]) -> List[Page]:
    from pypdf import PdfReader

    from backend.app.config import get_settings

    try:
        reader = PdfReader(str(path))
        pages = [Page(i + 1, (p.extract_text() or "")) for i, p in enumerate(reader.pages)]
    except Exception as exc:  # pypdf raises many types
        raise ParseError(f"Could not read PDF: {exc}") from exc

    scanned = [p for p in pages if len(p.text.strip()) < MIN_PAGE_TEXT_CHARS]
    if not scanned:
        return pages
    # Pages with real text. OCR problems are only fatal when OCR is the
    # ONLY way to get any text: a text PDF with one short title page must
    # never start failing because Tesseract is missing — it indexes its
    # text pages and the skipped scanned pages are logged.
    has_text = len(scanned) < len(pages)

    settings = get_settings()
    if not settings.OCR_ENABLED:
        if not has_text:
            raise ParseError(
                "No extractable text found: this looks like a scanned PDF and "
                "OCR is disabled (OCR_ENABLED=false). Enable OCR or upload a "
                "text version of the document."
            )
        log.warning("%s: %d scanned page(s) skipped (OCR_ENABLED=false)", path.name, len(scanned))
        return pages

    if len(scanned) > settings.OCR_MAX_PAGES:
        message = (
            f"This PDF has {len(scanned)} scanned pages needing OCR, over the "
            f"limit of {settings.OCR_MAX_PAGES} (OCR_MAX_PAGES) — OCR is slow "
            "and memory-heavy, so huge scans are refused instead of hanging. "
            "Split the PDF into smaller parts, or raise OCR_MAX_PAGES if the "
            "server has the RAM/time for it."
        )
        if not has_text:
            raise ParseError(message)
        log.warning("%s: %s Indexing text pages only.", path.name, message)
        return pages

    from backend.app.services.ocr import OcrError, ocr_pdf_pages

    if on_ocr_start is not None:
        on_ocr_start(len(scanned))
    try:
        ocr_text = ocr_pdf_pages(
            path, [p.number for p in scanned],
            language=settings.OCR_LANGUAGE, dpi=settings.OCR_DPI,
            tesseract_path=settings.OCR_TESSERACT_PATH,
        )
    except OcrError as exc:
        if not has_text:
            raise ParseError(str(exc)) from exc
        log.warning("%s: OCR unavailable (%s); indexing text pages only, "
                    "%d scanned page(s) skipped", path.name, exc, len(scanned))
        return pages

    for page in scanned:
        text = ocr_text.get(page.number, "").strip()
        if text:
            # Keep any small extracted fragment (e.g. a printed header the
            # scanner's own OCR layer caught) ahead of the OCR text.
            page.text = f"{page.text.strip()}\n{text}" if page.text.strip() else text
    if not any(p.text.strip() for p in pages):
        raise ParseError(
            "OCR ran but found no readable text in this scanned PDF. The scan "
            "may be too faint/blurred, handwritten (OCR reads print only), or "
            "in a language other than OCR_LANGUAGE="
            f"{settings.OCR_LANGUAGE}."
        )
    return pages


def parse_file(path: Path, on_ocr_start: Optional[Callable[[int], None]] = None) -> List[Page]:
    """Parse a file into pages. ``on_ocr_start(n_pages)`` fires once if
    (and only if) OCR is about to run, so ingestion can show an "ocr"
    status while the slow part happens."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        pages = _parse_pdf(path, on_ocr_start)
    elif ext == ".docx":
        import docx

        try:
            d = docx.Document(str(path))
        except Exception as exc:
            raise ParseError(f"Could not read DOCX: {exc}") from exc
        text = "\n".join(p.text for p in d.paragraphs)
        pages = [Page(1, text)]
    elif ext in (".txt", ".md"):
        pages = [Page(1, _decode(path.read_bytes()))]
    else:
        raise ParseError(f"Unsupported file type: {ext}")

    pages = [p for p in pages if p.text.strip()]
    if not pages:
        raise ParseError("No extractable text found (scanned PDFs need OCR first)")
    return pages


# Magic-byte checks so a renamed binary can't pose as a PDF/DOCX.
def sniff_matches_extension(head: bytes, ext: str) -> bool:
    ext = ext.lower()
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext == ".docx":
        return head.startswith(b"PK\x03\x04")
    if ext in (".txt", ".md"):
        return b"\x00" not in head[:4096]
    return False
