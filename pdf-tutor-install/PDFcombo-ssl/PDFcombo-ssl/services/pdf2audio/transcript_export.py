"""Transcript export: DOCX (python-docx) or PDF (PyMuPDF, already installed)."""

import os
import time
from pathlib import Path

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "/data/podcasts"))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def _output_path(fmt):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return OUTPUT_DIR / f"transcript_{stamp}.{fmt}"


def export_docx(transcript):
    from docx import Document

    doc = Document()
    for line in (transcript or "").splitlines():
        line = line.rstrip()
        doc.add_paragraph(line if line.strip() else "")

    path = _output_path("docx")
    doc.save(str(path))
    return str(path)


def export_pdf(transcript):
    import fitz

    doc = fitz.open()
    try:
        # A4-ish page with 1-inch margins; insert_textbox wraps text.
        rect = fitz.Rect(72, 72, 523, 770)
        chunks = []
        current = []
        current_len = 0
        for line in (transcript or "").splitlines():
            current.append(line)
            current_len += len(line)
            if current_len >= 3500:
                chunks.append("\n".join(current))
                current, current_len = [], 0
        if current:
            chunks.append("\n".join(current))
        if not chunks:
            chunks = [""]

        for chunk in chunks:
            page = doc.new_page(width=595, height=842)
            page.insert_textbox(
                rect, chunk, fontsize=11, fontname="helv",
                align=0,
            )

        path = _output_path("pdf")
        doc.save(str(path))
        return str(path)
    finally:
        doc.close()


def export_transcript(transcript, fmt):
    """Export transcript text to 'docx' or 'pdf'. Returns file path."""
    if not (transcript or "").strip():
        raise ValueError("Transcript is empty — nothing to export.")

    fmt = (fmt or "docx").strip().lower()
    if fmt == "pdf":
        return export_pdf(transcript)
    return export_docx(transcript)
