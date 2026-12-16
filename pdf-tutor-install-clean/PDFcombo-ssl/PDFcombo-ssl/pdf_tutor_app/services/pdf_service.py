import hashlib
import io
import os
from pathlib import Path

import pymupdf as fitz
from fastapi import HTTPException

from ..config import get_settings

EXTRACTION_VERSION = 1


def inspect_pdf(path: Path) -> tuple[int, list[dict], list[tuple[int, str, str]]]:
    try:
        with fitz.open(path) as document:
            if document.is_encrypted and not document.authenticate(""):
                raise HTTPException(422, "Password-protected PDFs are not supported.")
            if not document.page_count:
                raise HTTPException(422, "The PDF contains no pages.")
            pages = [
                (page_number, page.get_text("text").strip(), "pymupdf")
                for page_number, page in enumerate(document, start=1)
            ]
            outline = []
            for level, title, page_number in document.get_toc():
                outline.append(
                    {
                        "level": level,
                        "title": title,
                        "page": page_number if page_number > 0 else None,
                    }
                )
            return document.page_count, outline, pages
    except HTTPException:
        raise
    except (fitz.FileDataError, RuntimeError, ValueError) as error:
        raise HTTPException(422, f"Could not read the PDF: {error}") from error


def page_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_ocr_page(path: Path, page_number: int) -> str:
    settings = get_settings()
    if not settings.ocr_enabled:
        raise HTTPException(409, "OCR is disabled. Set OCR_ENABLED=true to enable it.")
    try:
        import pytesseract
        from PIL import Image
    except ImportError as error:
        raise HTTPException(
            503, "OCR dependencies are missing; install pytesseract and Pillow."
        ) from error

    if settings.tesseract_path:
        if not Path(settings.tesseract_path).is_file():
            raise HTTPException(
                503, f"Tesseract executable was not found at {settings.tesseract_path}."
            )
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_path
    try:
        with fitz.open(path) as document:
            if page_number < 1 or page_number > document.page_count:
                raise HTTPException(404, "Page number is outside this document.")
            pixmap = document.load_page(page_number - 1).get_pixmap(
                matrix=fitz.Matrix(2, 2), alpha=False
            )
        with Image.open(io.BytesIO(pixmap.tobytes("png"))) as image:
            return pytesseract.image_to_string(image).strip()
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(503, f"OCR failed for page {page_number}: {error}") from error


def ocr_document_text(file_bytes: bytes) -> str:
    settings = get_settings()
    if not settings.ocr_enabled:
        return ""
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return ""
    if settings.tesseract_path:
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_path
    pages = []
    with fitz.open(stream=file_bytes, filetype="pdf") as document:
        for page in document:
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            with Image.open(io.BytesIO(pixmap.tobytes("png"))) as image:
                pages.append(pytesseract.image_to_string(image))
    return "\n\n".join(pages)
