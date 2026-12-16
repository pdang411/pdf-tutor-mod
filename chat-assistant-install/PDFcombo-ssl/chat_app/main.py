"""FastAPI entry point for the standalone green AI Assistant on port 8520."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, services as svc

STATIC_DIR = Path(__file__).resolve().parent / "static"
Provider = Literal["ollama", "openrouter"]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    provider: Provider = "ollama"
    api_key: str | None = None
    voice: str | None = None
    system_prompt: str = config.DEFAULT_SYSTEM_PROMPT
    tts_enabled: bool = True
    history: list[ChatMessage] = Field(default_factory=list)


app = FastAPI(title="AI Assistant", docs_url=None, redoc_url=None)


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "tts": svc.tts_health(),
        "providers": ["ollama", "openrouter"],
        "default_model": config.OLLAMA_MODEL,
        "default_openrouter_model": config.OPENROUTER_MODEL,
        "openrouter_configured": bool(config.OPENROUTER_API_KEY),
        "ollama_url": config.LLM_URL,
    }


@app.get("/api/models")
def models(
    provider: Provider = "ollama",
    x_openrouter_key: str | None = Header(default=None, alias="X-OpenRouter-Key"),
) -> dict[str, Any]:
    try:
        result = svc.list_models(provider, x_openrouter_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - client/network errors
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"provider": provider, "models": result}


@app.get("/api/voices")
def voices() -> dict[str, Any]:
    return {
        "voices": svc.fetch_voices(),
        "default": config.DEFAULT_VOICE,
    }


# ---------------------------------------------------------------------------
# Speech
# ---------------------------------------------------------------------------
@app.post("/api/synthesize")
def synthesize(payload: dict[str, Any] = Body(...)) -> Response:
    text = str(payload.get("text", ""))
    if not text.strip():
        raise HTTPException(status_code=400, detail="Text is required")
    try:
        wav = svc.synthesize(text, payload.get("voice"))
    except Exception as exc:  # noqa: BLE001 - upstream Piper error
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not wav:
        raise HTTPException(status_code=502, detail="TTS returned no audio")
    return Response(content=wav, media_type="audio/wav")


# ---------------------------------------------------------------------------
# Streaming chat
# ---------------------------------------------------------------------------
@app.post("/api/chat")
def chat(
    payload: ChatRequest,
    x_openrouter_key: str | None = Header(default=None, alias="X-OpenRouter-Key"),
) -> StreamingResponse:
    message = payload.message.strip()
    model = payload.model.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message is required")
    if not model:
        raise HTTPException(status_code=400, detail="Model is required")

    events = svc.chat_events(
        message=message,
        model=model,
        provider=payload.provider,
        api_key=payload.api_key or x_openrouter_key,
        history=[item.model_dump() for item in payload.history],
        system_prompt=payload.system_prompt,
        tts_enabled=payload.tts_enabled,
        voice=payload.voice,
    )
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# The static GUI must be mounted last so API routes take precedence.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


if __name__ == "__main__":  # pragma: no cover - local convenience
    import uvicorn

    kwargs: dict[str, Any] = {"host": config.APP_HOST, "port": config.APP_PORT}
    if config.SSL_CERT and config.SSL_KEY:
        kwargs.update(ssl_certfile=config.SSL_CERT, ssl_keyfile=config.SSL_KEY)
    uvicorn.run(app, **kwargs)
