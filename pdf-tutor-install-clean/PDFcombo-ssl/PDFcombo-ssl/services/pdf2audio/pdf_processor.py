from __future__ import annotations

import hashlib
import json
import os
import re
from io import BytesIO
from pathlib import Path

import fitz  # PyMuPDF

# --- Optional OCR dependencies (scanned / image-only PDFs) ---
try:
    from PIL import Image
except Exception:  # pragma: no cover - optional dependency
    Image = None

try:
    import pytesseract
except Exception:  # pragma: no cover - optional dependency
    pytesseract = None


TESSERACT_PATH = os.getenv("TESSERACT_PATH", "")

# Minimum native characters before we trust the text layer instead of OCR.
OCR_TEXT_THRESHOLD = int(os.getenv("PDF2AUDIO_OCR_THRESHOLD", "20"))


CACHE_ROOT = Path("/data/cache")


def _rgb_from_span(color):
    """PyMuPDF span colors are packed 0xRRGGBB ints."""
    if not isinstance(color, int):
        return None
    return (
        (color >> 16) & 0xFF,
        (color >> 8) & 0xFF,
        color & 0xFF,
    )


def _rgb_from_drawing(entry):
    """Drawing color/fill is a (r, g, b) tuple in 0..1 or 0..255."""
    for key in ("color", "fill"):
        c = entry.get(key)
        if (
            isinstance(c, (tuple, list))
            and len(c) >= 3
        ):
            r, g, b = c[0], c[1], c[2]
            if not all(
                isinstance(v, (int, float))
                for v in (r, g, b)
            ):
                continue
            if max(r, g, b) <= 1.0:
                r, g, b = r * 255, g * 255, b * 255
            return (r, g, b)
    return None


def _is_green_rgb(rgb) -> bool:
    """Green-dominant RGB (green check marks / green text)."""
    if not rgb:
        return False
    r, g, b = rgb
    return (
        g > 90
        and g > r * 1.25
        and g > b * 1.25
    )


def _canonical_line(text: str) -> str:
    return re.sub(
        r"\s+", " ", text.strip()
    ).strip(".:- ").lower()


def _rect_values(rect):
    if rect is None:
        return None
    if isinstance(rect, (tuple, list)):
        return rect[0], rect[1], rect[2], rect[3]
    x0, y0, x1, y1 = rect.x0, rect.y0, rect.x1, rect.y1
    return x0, y0, x1, y1


def _page_text_lines(page):
    """(bbox, text, is_green) for every text line on the page."""
    rows = []
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(
                s.get("text", "")
                for s in spans
            ).strip()
            if not text:
                continue
            green = any(
                _is_green_rgb(
                    _rgb_from_span(
                        s.get("color")
                    )
                )
                for s in spans
            )
            rows.append({
                "bbox": line.get("bbox") or (0, 0, 0, 0),
                "text": text,
                "green": green,
            })
    return rows


def _green_drawing_rects(page):
    """BBoxes of vector drawings (e.g. check marks) drawn in green."""
    rects = []
    try:
        for entry in page.get_drawings():
            if not _is_green_rgb(
                _rgb_from_drawing(entry)
            ):
                continue
            values = _rect_values(entry.get("rect"))
            if values is not None:
                rects.append(values)
    except Exception:
        pass
    return rects


def _rect_touches_line(rect, bbox):
    rx0, ry0, rx1, ry1 = rect
    lx0, ly0, lx1, ly1 = bbox
    y_overlap = min(ry1, ly1) - max(ry0, ly0)
    if y_overlap < 1:
        return False
    x_near = (
        rx1 >= lx0 - 60
        and rx0 <= lx1 + 60
    )
    return x_near


def _page_marked_lines(page) -> set:
    """Option lines on a page that carry a green mark."""
    marked = set()
    rows = _page_text_lines(page)
    for row in rows:
        if row["green"]:
            marked.add(
                _canonical_line(row["text"])
            )

    green_rects = _green_drawing_rects(page)
    if green_rects:
        for row in rows:
            if row["green"]:
                continue
            bbox = _rect_values(row["bbox"]) or (0, 0, 0, 0)
            if any(
                _rect_touches_line(r, bbox)
                for r in green_rects
            ):
                marked.add(
                    _canonical_line(row["text"])
                )
    return marked


def extract_marked_option_lines(pdf_path: str) -> set:
    """Canonical option lines marked green (text color or check mark).

    The correct answer on quiz PDFs is usually indicated by a green
    check mark next to the option (or the option text itself rendered
    in green). This reads that visual signal instead of guessing.
    """
    cache = cache_dir(pdf_path)
    out = cache / "marked_options.json"

    if out.exists():
        return set(
            json.loads(
                out.read_text(encoding="utf-8")
            )
        )

    marked = set()

    doc = fitz.open(pdf_path)
    try:
        for page in doc:
            marked |= _page_marked_lines(page)
    finally:
        doc.close()

    out.write_text(
        json.dumps(sorted(marked)),
        encoding="utf-8",
    )

    return marked


def file_sha256(path: str) -> str:
    h = hashlib.sha256()

    with open(path, "rb") as f:
        for block in iter(
            lambda: f.read(1024 * 1024),
            b""
        ):
            h.update(block)

    return h.hexdigest()


def cache_dir(pdf_path: str) -> Path:
    folder = CACHE_ROOT / file_sha256(pdf_path)
    folder.mkdir(
        parents=True,
        exist_ok=True
    )
    return folder


def ocr_available() -> bool:
    """True when Tesseract (pytesseract + PIL) is importable."""
    return pytesseract is not None and Image is not None


def ocr_image_to_text(image_bytes: bytes) -> str:
    """Run Tesseract OCR on a single PNG/JPEG image.

    Returns the extracted text, or "" when OCR is unavailable or fails.
    """
    if pytesseract is None or Image is None:
        return ""
    try:
        if TESSERACT_PATH:
            pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH
        img = Image.open(BytesIO(image_bytes))
        return (pytesseract.image_to_string(img) or "").strip()
    except Exception as e:
        print(f"OCR failed: {e}")
        return ""


def ocr_page(page, zoom: float = 2.0) -> str:
    """Render an already-open PyMuPDF page to PNG and OCR it."""
    try:
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        return ocr_image_to_text(pix.tobytes("png"))
    except Exception as e:
        print(f"PDF page OCR failed: {e}")
        return ""


def ocr_pdf_file(pdf_path: str, zoom: float = 2.0) -> str:
    """OCR every page of a PDF via PyMuPDF rendering + Tesseract."""
    if not ocr_available():
        return ""
    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        print(f"PDF file OCR failed: {e}")
        return ""
    try:
        results = []
        for page in doc:
            results.append(ocr_page(page, zoom=zoom))
        return "\n\n".join(results)
    finally:
        doc.close()


def fast_extract_pdf(
    pdf_path: str,
    use_ocr: bool = False,
    ocr_zoom: float = 2.0,
) -> str:
    """
    Fast extraction using PyMuPDF.

    Cached by PDF SHA-256. When ``use_ocr`` is True, pages without a
    usable text layer (scanned / image-only) fall back to Tesseract OCR.
    """

    cache = cache_dir(pdf_path)
    if use_ocr:
        output = cache / f"extracted_ocr_{float(ocr_zoom):.1f}.txt"
    else:
        output = cache / "extracted.txt"

    if output.exists():
        return output.read_text(
            encoding="utf-8"
        )

    doc = fitz.open(pdf_path)

    pages = []

    try:
        for page_number, page in enumerate(
            doc,
            start=1
        ):
            text = page.get_text(
                "text",
                sort=True
            )

            if (
                use_ocr
                and ocr_available()
                and len((text or "").strip())
                < OCR_TEXT_THRESHOLD
            ):
                ocr_text = ocr_page(page, zoom=ocr_zoom)
                if ocr_text.strip():
                    text = ocr_text

            if text and text.strip():
                pages.append(
                    f"[PAGE {page_number}]\n"
                    f"{text.strip()}"
                )
    finally:
        doc.close()

    result = "\n\n".join(pages)

    output.write_text(
        result,
        encoding="utf-8"
    )

    return result


def find_repeated_lines(
    text: str,
    threshold: float = 0.60
):
    pages = re.split(
        r"\[PAGE\s+\d+\]",
        text
    )

    pages = [
        p for p in pages
        if p.strip()
    ]

    if len(pages) < 3:
        return set()

    counts = {}

    for page in pages:
        seen = set()

        for line in page.splitlines():
            line = line.strip()

            if len(line) >= 3:
                seen.add(line)

        for line in seen:
            counts[line] = (
                counts.get(line, 0) + 1
            )

    minimum = max(
        2,
        int(len(pages) * threshold)
    )

    return {
        line
        for line, count in counts.items()
        if count >= minimum
    }


def clean_pdf_text(text: str) -> str:
    """
    Remove common PDF noise without
    requiring another LLM call.
    """

    cache_key = hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()

    folder = CACHE_ROOT / cache_key
    folder.mkdir(
        parents=True,
        exist_ok=True
    )

    output = folder / "cleaned.txt"

    if output.exists():
        return output.read_text(
            encoding="utf-8"
        )

    repeated = find_repeated_lines(text)

    parts = re.split(
        r"(\[PAGE\s+\d+\])",
        text
    )

    cleaned_parts = []

    for part in parts:

        if not part.strip():
            continue

        if re.fullmatch(
            r"\[PAGE\s+\d+\]",
            part.strip()
        ):
            cleaned_parts.append(
                part.strip()
            )
            continue

        lines = []

        for line in part.splitlines():
            line = line.strip()

            if not line:
                continue

            if line in repeated:
                continue

            if re.fullmatch(
                r"\d+",
                line
            ):
                continue

            if re.fullmatch(
                r"page\s+\d+"
                r"(\s+of\s+\d+)?",
                line,
                re.IGNORECASE
            ):
                continue

            lines.append(line)

        page_text = "\n".join(lines)

        # Repair PDF line-wrap hyphenation.
        page_text = re.sub(
            r"-\s*\n\s*",
            "",
            page_text
        )

        # Join ordinary line wrapping.
        page_text = re.sub(
            r"\s*\n\s*",
            " ",
            page_text
        )

        # Normalize spaces.
        page_text = re.sub(
            r"[ \t]+",
            " ",
            page_text
        )

        if page_text.strip():
            cleaned_parts.append(
                page_text.strip()
            )

    cleaned = "\n\n".join(
        cleaned_parts
    )

    output.write_text(
        cleaned,
        encoding="utf-8"
    )

    return cleaned


def split_into_sections(
    text: str,
    max_chars: int = 18000
):
    """
    Chunk without another LLM call.

    The goal is to keep Ollama context
    manageable while minimizing requests.
    """

    paragraphs = re.split(
        r"\n\s*\n",
        text
    )

    sections = []
    current = []
    current_size = 0

    for paragraph in paragraphs:

        paragraph = paragraph.strip()

        if not paragraph:
            continue

        size = len(paragraph)

        if (
            current
            and current_size + size
            > max_chars
        ):
            sections.append(
                "\n\n".join(current)
            )

            current = []
            current_size = 0

        current.append(paragraph)
        current_size += size

    if current:
        sections.append(
            "\n\n".join(current)
        )

    return sections


def save_sections(
    pdf_path: str,
    sections
):
    folder = cache_dir(pdf_path)

    output = folder / "sections.json"

    output.write_text(
        json.dumps(
            sections,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    return output
