from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from openai import OpenAIError
from pydantic import BaseModel, Field

from . import config, services as svc

STATIC_DIR = Path(__file__).resolve().parent / "static"
Provider = Literal["ollama", "openrouter"]
DEFAULT_VOICES = ["en_US-lessac-medium", "en_US-amy-low"]


class AudioRequest(BaseModel):
    transcript: str = Field(..., min_length=1)
    voice_a: str = DEFAULT_VOICES[0]
    voice_b: str = DEFAULT_VOICES[1]


app = FastAPI(title="PDF2Audio Podcast Maker", docs_url=None, redoc_url=None)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "piper_url": config.PIPER_URL,
        "openrouter_configured": bool(config.OPENROUTER_API_KEY),
        "default_models": {
            "ollama": config.OLLAMA_MODEL,
            "openrouter": config.OPENROUTER_MODEL,
        },
    }


@app.get("/api/models")
def models(provider: Provider = "ollama") -> dict[str, Any]:
    try:
        available = svc.list_models(provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OpenAIError as exc:
        raise HTTPException(status_code=502, detail=f"Model listing failed: {exc}") from exc
    return {"provider": provider, "models": available}


@app.get("/api/voices")
def voices() -> dict[str, Any]:
    try:
        available = svc.fetch_voices()
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=f"Piper voice lookup failed: {exc}") from exc
    return {"voices": available, "defaults": DEFAULT_VOICES}


@app.post("/api/draft")
async def draft(
    files: list[UploadFile] = File(...),
    provider: Provider = Form("ollama"),
    model: str = Form(...),
    template: str = Form("Podcast"),
    subject: str = Form(""),
    podcast_title: str = Form(""),
    instructions: str = Form(""),
    intro_instructions: str = Form(""),
    dialog_instructions: str = Form(""),
    previous_transcript: str = Form(""),
    feedback: str = Form(""),
) -> dict[str, str]:
    if not model.strip():
        raise HTTPException(status_code=400, detail="Choose a model first.")

    uploads: list[tuple[str, bytes]] = []
    total_bytes = 0
    for upload in files:
        content = await upload.read()
        total_bytes += len(content)
        if total_bytes > config.MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(
                status_code=413,
                detail=f"PDF uploads exceed the {config.MAX_UPLOAD_MB} MB limit.",
            )
        uploads.append((upload.filename or "", content))
        await upload.close()

    try:
        source = svc.extract_pdf_text(uploads)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if len(source) > config.MAX_SOURCE_CHARS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Extracted text exceeds the {config.MAX_SOURCE_CHARS:,} character "
                "limit. Use fewer pages or smaller PDFs."
            ),
        )

    try:
        transcript = svc.draft_script(
            source=source,
            provider=provider,
            model=model.strip(),
            template=template.strip(),
            subject=subject.strip(),
            podcast_title=podcast_title.strip(),
            instructions=instructions.strip(),
            intro_instructions=intro_instructions.strip(),
            dialog_instructions=dialog_instructions.strip(),
            previous_transcript=previous_transcript,
            feedback=feedback,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OpenAIError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=f"Draft generation failed: {exc}") from exc
    return {"transcript": transcript}


@app.post("/api/audio")
def audio(payload: AudioRequest) -> dict[str, str]:
    try:
        audio_id = svc.generate_audio(
            payload.transcript,
            payload.voice_a,
            payload.voice_b,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (requests.RequestException, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=f"Audio generation failed: {exc}") from exc
    return {"audio_url": f"/api/audio/{audio_id}", "audio_id": audio_id}


@app.get("/api/audio/{audio_id}")
def download_audio(audio_id: str) -> FileResponse:
    try:
        safe_id = str(UUID(audio_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Audio file not found.") from exc
    path = config.OUTPUT_DIR / f"{safe_id}.mp3"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Audio file not found.")
    return FileResponse(path, media_type="audio/mpeg", filename=f"podcast-{safe_id}.mp3")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
