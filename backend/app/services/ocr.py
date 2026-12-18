"""OCR fallback for scanned (image-only) PDF pages, via Tesseract.

Only pages with no extractable text reach this module (see parsing.py);
normal text PDFs never pay the OCR cost. Pages are rendered to PNG with
pypdfium2 (PDFium — no Poppler/Ghostscript needed, works on Windows) and
piped to the Tesseract CLI over stdin/stdout, so no temp files and no
pytesseract/Pillow glue beyond encoding the PNG.

Tesseract itself is a system binary, not a pip package:
  Windows:  winget install -e --id UB-Mannheim.TesseractOCR
  Debian:   sudo apt install tesseract-ocr        (the Docker image does this)
If it is missing, uploads of scanned PDFs fail with a friendly,
actionable error instead of a stack trace; text PDFs are unaffected.
"""
import io
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Iterable

log = logging.getLogger(__name__)

# One page at 200 DPI takes Tesseract a few seconds on a small CPU;
# 120s is generous headroom, and stops a pathological page hanging the
# ingestion worker forever.
_PAGE_TIMEOUT_SECONDS = 120

MISSING_TESSERACT_MESSAGE = (
    "This PDF is a scanned image with no extractable text, and OCR is not "
    "available because Tesseract is not installed on the server. Install it "
    "once, then re-upload: Windows: winget install -e --id "
    "UB-Mannheim.TesseractOCR  |  Debian/Ubuntu: sudo apt install "
    "tesseract-ocr  |  Docker: already included in this app's image "
    "(rebuild/redeploy). Or set OCR_TESSERACT_PATH to the tesseract binary."
)


class OcrError(Exception):
    """OCR could not run; message is safe to show to the uploader."""


def find_tesseract(configured_path: str = "") -> str | None:
    """Locate the tesseract binary: explicit setting, PATH, then the
    default Windows install folder (the UB-Mannheim installer does not
    always update PATH for already-open shells/services)."""
    if configured_path:
        return configured_path if Path(configured_path).exists() else None
    found = shutil.which("tesseract")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        candidate = Path(base) / "Tesseract-OCR" / "tesseract.exe"
        if candidate.exists():
            return str(candidate)
    return None


def _run_tesseract(exe: str, png: bytes, language: str, dpi: int) -> str:
    """OCR one PNG via `tesseract stdin stdout`. Split out so tests can
    fake the binary (CI has no Tesseract installed)."""
    try:
        proc = subprocess.run(
            [exe, "stdin", "stdout", "-l", language, "--dpi", str(dpi)],
            input=png, capture_output=True, timeout=_PAGE_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise OcrError(MISSING_TESSERACT_MESSAGE) from exc
    except subprocess.TimeoutExpired as exc:
        raise OcrError(
            f"OCR timed out after {_PAGE_TIMEOUT_SECONDS}s on one page. "
            "Try a smaller/cleaner scan, or lower OCR_DPI."
        ) from exc
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", "replace").strip()
        if "Failed loading language" in stderr or "Could not initialize tesseract" in stderr:
            raise OcrError(
                f"Tesseract has no language data for OCR_LANGUAGE='{language}'. "
                "Install that language pack (e.g. apt install "
                f"tesseract-ocr-{language}, or re-run the Windows installer and "
                "tick the language), or set OCR_LANGUAGE=eng."
            )
        raise OcrError(f"OCR failed (tesseract exited {proc.returncode}): {stderr[:200]}")
    return proc.stdout.decode("utf-8", "replace")


def ocr_pdf_pages(path: Path, page_numbers: Iterable[int], *, language: str,
                  dpi: int, tesseract_path: str = "") -> Dict[int, str]:
    """Render the given 1-based pages and OCR each one.

    Returns {page_number: text}; pages Tesseract reads nothing from map
    to "". Raises OcrError with a user-facing message on any failure.
    Memory: one page image at a time (~1700x2200 px at 200 DPI), freed
    before the next — important on Render's free 512 MB instances.
    """
    exe = find_tesseract(tesseract_path)
    if not exe:
        raise OcrError(MISSING_TESSERACT_MESSAGE)
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # requirements.txt installs it; this is a broken env
        raise OcrError(
            "OCR dependencies are missing (pypdfium2). Run: "
            "pip install -r backend/requirements.txt, then restart."
        ) from exc

    results: Dict[int, str] = {}
    pdf = pdfium.PdfDocument(str(path))
    try:
        for number in page_numbers:
            page = pdf[number - 1]
            try:
                bitmap = page.render(scale=dpi / 72)
                try:
                    image = bitmap.to_pil()
                finally:
                    bitmap.close()
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                del image
            finally:
                page.close()
            log.info("OCR page %s of %s (%s, %s DPI)", number, path.name, language, dpi)
            results[number] = _run_tesseract(exe, buffer.getvalue(), language, dpi)
    except OcrError:
        raise
    except Exception as exc:  # corrupt page, render failure, ...
        raise OcrError(f"Could not render scanned PDF pages for OCR: {exc}") from exc
    finally:
        pdf.close()
    return results
