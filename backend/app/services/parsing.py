"""Extract text from uploaded files, page by page."""
from dataclasses import dataclass
from pathlib import Path
from typing import List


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


def parse_file(path: Path) -> List[Page]:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(str(path))
            pages = [Page(i + 1, (p.extract_text() or "")) for i, p in enumerate(reader.pages)]
        except Exception as exc:  # pypdf raises many types
            raise ParseError(f"Could not read PDF: {exc}") from exc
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
