"""Configuration for the standalone AI Assistant on port 8520.

This app is intentionally separate from ``pdf_tutor_app``, ``pdf_reader_app``
and ``quiz_app``. All settings are environment-driven so the same code works
locally and inside Docker.
"""

from __future__ import annotations

import os


def _base(value: str) -> str:
    return value.strip().rstrip("/")


# Ollama / OpenAI-compatible local endpoint (used by the old Streamlit app).
LLM_URL = _base(os.getenv("LLM_URL", "http://192.168.1.16:11434/v1"))
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", os.getenv("LLM_MODEL", "qwen3.5:latest")).strip()
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))

# OpenRouter (OpenAI-compatible) endpoint.
OPENROUTER_BASE_URL = _base(
    os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
)
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip()

# Piper TTS service shared with the other apps.
TTS_BASE_URL = _base(os.getenv("TTS_BASE_URL", "http://localhost:5000"))
TTS_TIMEOUT = float(os.getenv("TTS_TIMEOUT_SECONDS", "180"))

DEFAULT_SYSTEM_PROMPT = os.getenv(
    "CHAT_SYSTEM_PROMPT",
    "You are a helpful assistant. Keep responses concise.",
)
DEFAULT_VOICE = os.getenv("CHAT_DEFAULT_VOICE", "en_GB-alba-medium")
HISTORY_LIMIT = int(os.getenv("CHAT_HISTORY_LIMIT", "10"))

APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = int(os.getenv("APP_PORT", "8520"))
SSL_CERT = os.getenv("CHAT_SSL_CERT", "")
SSL_KEY = os.getenv("CHAT_SSL_KEY", "")
