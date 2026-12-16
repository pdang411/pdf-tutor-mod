"""FastAPI entry point for the standalone PDF Audiobook Reader.

This app is intentionally independent from ``pdf_tutor_app`` and ``quiz_app``.
It serves its own green-themed browser GUI from ``pdf_reader_app/static``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from . import services as svc
from .config import APP_HOST, APP_PORT, MAX_UPLOAD_MB, SSL_CERT, SSL_KEY


@asynccontextmanager
async def lifespan(_: FastAPI):
    svc.setup_ffmpeg()
    yield


app = FastAPI(title="PDF Audiobook Reader", lifespan=lifespan)


def _document(doc_id: str) -> dict[str, Any]:
    try:
        return svc.documents.get(doc_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _bytes(doc_id: str) -> bytes:
    try:
        return svc.documents.get_bytes(doc_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Health / metadata
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "tts": svc.tts_health(),
        "ocr": svc.pytesseract is not None,
        "ffmpeg": svc.ffmpeg_available(),
        "max_upload_mb": MAX_UPLOAD_MB,
    }


@app.get("/api/voices")
def voices() -> dict[str, Any]:
    return svc.fetch_voices()


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
@app.get("/api/documents/local")
def local_documents() -> list[dict[str, Any]]:
    return svc.list_local_pdfs()


@app.post("/api/documents/local", status_code=201)
def open_local_document(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    path = Path(str(payload.get("path", ""))).expanduser()
    allowed = Path(svc.LOCAL_PDF_DIR).resolve()
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail="Invalid path") from exc
    if not resolved.is_relative_to(allowed):
        raise HTTPException(status_code=403, detail="Path is outside the PDF folder")
    if not resolved.is_file() or resolved.suffix.lower() != ".pdf":
        raise HTTPException(status_code=404, detail="PDF file not found")
    data = resolved.read_bytes()
    doc_id = svc.documents.put(data, resolved.name, "local", path=resolved)
    return _document_summary(doc_id)


@app.post("/api/documents", status_code=201)
async def upload_document(file: UploadFile = File(...)) -> dict[str, Any]:
    if file.content_type not in ("application/pdf", None) and not (
        file.filename or ""
    ).lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Only PDF files are supported")
    data = await file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF exceeds the upload limit")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=415, detail="File does not look like a PDF")
    doc_id = svc.documents.put(data, file.filename or "document.pdf")
    return _document_summary(doc_id)


def _document_summary(doc_id: str) -> dict[str, Any]:
    item = _document(doc_id)
    data = svc.documents.get_bytes(doc_id)
    return {
        "id": doc_id,
        "name": item["name"],
        "source": item["source"],
        "page_count": svc.pdf_page_count(data),
        "size": len(data),
        "bookmarks": svc.pdf_bookmarks(data),
    }


@app.get("/api/documents/{doc_id}")
def document_detail(doc_id: str) -> dict[str, Any]:
    return _document_summary(doc_id)


@app.get("/api/documents/{doc_id}/file")
def document_file(doc_id: str) -> Response:
    """Serve the raw PDF bytes to the browser's PDF.js renderer."""
    _document(doc_id)
    return Response(
        content=_bytes(doc_id),
        media_type="application/pdf",
        headers={"Cache-Control": "private, max-age=300"},
    )


@app.delete("/api/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str) -> Response:
    _document(doc_id)
    svc.documents.delete(doc_id)
    return Response(status_code=204)


@app.get("/api/documents/{doc_id}/pages/{page}")
def page_text(doc_id: str, page: int, ocr: bool = False) -> dict[str, Any]:
    data = _bytes(doc_id)
    total = svc.pdf_page_count(data)
    if page < 1 or page > total:
        raise HTTPException(status_code=400, detail="Page out of range")
    return {
        "page": page,
        "text": svc.pdf_page_text(data, page - 1, use_ocr=ocr),
        "ocr": ocr and svc.pytesseract is not None,
    }


@app.get("/api/documents/{doc_id}/pages/{page}/image")
def page_image(doc_id: str, page: int, zoom: float | None = None) -> Response:
    data = _bytes(doc_id)
    total = svc.pdf_page_count(data)
    if page < 1 or page > total:
        raise HTTPException(status_code=400, detail="Page out of range")
    image = svc.pdf_page_image(data, page - 1, zoom or svc.PDF_RENDER_ZOOM)
    if image is None:
        raise HTTPException(status_code=500, detail="Page render failed")
    return Response(content=image, media_type="image/png")


# ---------------------------------------------------------------------------
# Speech and voice commands
# ---------------------------------------------------------------------------
@app.post("/api/synthesize")
def synthesize(payload: dict[str, Any] = Body(...)) -> Response:
    text = str(payload.get("text", ""))
    if not text.strip():
        raise HTTPException(status_code=400, detail="Text is required")
    try:
        wav = svc.synthesize_speech(
            text,
            rate=float(payload.get("rate", 1.0)),
            voice=payload.get("voice"),
            speaker_id=payload.get("speaker_id"),
            length_scale=payload.get("length_scale"),
            noise_scale=payload.get("noise_scale"),
            noise_w_scale=payload.get("noise_w_scale"),
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"TTS failed: {exc}") from exc
    if not wav:
        raise HTTPException(status_code=502, detail="TTS returned no audio")
    return Response(
        content=wav,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/voice-command")
def voice_command(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return svc.parse_voice_command(str(payload.get("text", "")))


@app.post("/api/llm")
def llm(payload: dict[str, Any] = Body(...)) -> dict[str, str]:
    try:
        return {"reply": svc.llm_generate(str(payload.get("prompt", "")))}
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Static GUI (always last so API routes win)
# ---------------------------------------------------------------------------
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


if __name__ == "__main__":  # pragma: no cover - convenience launcher
    import uvicorn

    kwargs: dict[str, Any] = {"host": APP_HOST, "port": APP_PORT}
    if SSL_CERT and SSL_KEY:
        kwargs.update(ssl_certfile=SSL_CERT, ssl_keyfile=SSL_KEY)
    uvicorn.run(app, **kwargs)
