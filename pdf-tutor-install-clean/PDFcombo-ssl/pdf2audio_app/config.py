from __future__ import annotations

import os
from pathlib import Path


def _base(value: str) -> str:
    return value.strip().rstrip("/")


OLLAMA_BASE_URL = _base(
    os.getenv(
        "OLLAMA_BASE_URL",
        os.getenv("LLM_URL", "http://192.168.1.16:11434/v1"),
    )
)
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.5:latest").strip()
OPENROUTER_BASE_URL = _base(
    os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
)
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip()
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "180"))

PIPER_URL = _base(os.getenv("TTS_BASE_URL", "http://localhost:5000"))
PIPER_TIMEOUT_SECONDS = float(os.getenv("PIPER_TIMEOUT_SECONDS", "600"))
OUTPUT_DIR = Path(os.getenv("PDF2AUDIO_OUTPUT_DIR", "/app/data/podcasts"))
MAX_UPLOAD_MB = int(os.getenv("PDF2AUDIO_MAX_UPLOAD_MB", "100"))
MAX_SOURCE_CHARS = int(os.getenv("PDF2AUDIO_MAX_SOURCE_CHARS", "120000"))

APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = int(os.getenv("APP_PORT", "8522"))
