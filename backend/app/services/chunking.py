"""Recursive character text splitter with overlap, plus light section-title detection."""
import re
from dataclasses import dataclass
from typing import List, Optional

from backend.app.services.parsing import Page

SEPARATORS = ["\n\n", "\n", ". ", " ", ""]


@dataclass
class TextChunk:
    index: int
    text: str
    page_number: int
    section_title: Optional[str] = None


def _split(text: str, size: int, seps: List[str]) -> List[str]:
    if len(text) <= size:
        return [text]
    sep = seps[0]
    rest = seps[1:]
    if sep == "":
        return [text[i:i + size] for i in range(0, len(text), size)]
    parts = text.split(sep)
    out: List[str] = []
    for i, part in enumerate(parts):
        piece = part + (sep if i < len(parts) - 1 else "")
        if len(piece) > size:
            out.extend(_split(piece, size, rest))
        else:
            out.append(piece)
    return out


def _merge(pieces: List[str], size: int, overlap: int) -> List[str]:
    chunks: List[str] = []
    current = ""
    for piece in pieces:
        if len(current) + len(piece) <= size:
            current += piece
            continue
        if current.strip():
            chunks.append(current.strip())
        tail = current[-overlap:] if overlap and current else ""
        # start the overlap on a word boundary
        if tail and " " in tail:
            tail = tail[tail.index(" ") + 1:]
        current = (tail + piece) if len(tail) + len(piece) <= size else piece
    if current.strip():
        chunks.append(current.strip())
    return chunks


def split_text(text: str, chunk_size: int = 1000, chunk_overlap: int = 150) -> List[str]:
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")
    text = re.sub(r"[ \t]+", " ", text).strip()
    if not text:
        return []
    return _merge(_split(text, chunk_size, SEPARATORS), chunk_size, chunk_overlap)


_HEADING = re.compile(r"^(#{1,6}\s+.+|[A-Z][A-Za-z0-9 ,&'\-]{2,80}:?|\d+(\.\d+)*\s+[A-Z].{2,80})$")


def detect_heading(text: str) -> Optional[str]:
    for line in text.splitlines()[:3]:
        line = line.strip()
        if 3 <= len(line) <= 90 and _HEADING.match(line) and not line.endswith("."):
            return line.lstrip("#").strip()
    return None


def chunk_pages(pages: List[Page], chunk_size: int, chunk_overlap: int) -> List[TextChunk]:
    out: List[TextChunk] = []
    last_heading: Optional[str] = None
    for page in pages:
        for piece in split_text(page.text, chunk_size, chunk_overlap):
            heading = detect_heading(piece)
            if heading:
                last_heading = heading
            out.append(TextChunk(len(out), piece, page.number, heading or last_heading))
    return out
