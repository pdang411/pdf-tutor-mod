"""Backend services for the standalone AI Assistant (port 8520).

Handles Ollama/OpenRouter model discovery, streaming chat and Piper TTS.
Kept independent from ``pdf_tutor_app.services`` on purpose.
"""

from __future__ import annotations

import base64
import json
from typing import Any, Iterator

import requests
from openai import OpenAI

from pipertalk.tts_utils import clean_text_for_tts

from . import config

_session = requests.Session()
_adapter = requests.adapters.HTTPAdapter(
    pool_connections=1,
    pool_maxsize=4,
    max_retries=1,
)
_session.mount("http://", _adapter)
_session.mount("https://", _adapter)


# ---------------------------------------------------------------------------
# Piper TTS
# ---------------------------------------------------------------------------
def tts_health() -> bool:
    """Return True when the Piper HTTP service answers."""
    try:
        response = _session.get(f"{config.TTS_BASE_URL}/health", timeout=3)
        return response.ok
    except requests.RequestException:
        return False


def fetch_voices() -> list[str]:
    """Read available voice IDs from Piper's /voices or /voices.json."""
    for endpoint in ("/voices", "/voices.json"):
        try:
            response = _session.get(f"{config.TTS_BASE_URL}{endpoint}", timeout=8)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError):
            continue

        names: list[str] = []
        if isinstance(data, dict):
            names = [str(key) for key in data.keys() if key]
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, str) and item:
                    names.append(item)
                elif isinstance(item, dict):
                    for key in ("id", "name", "voice", "model"):
                        value = item.get(key)
                        if value:
                            names.append(str(value))
                            break
        if names:
            return sorted(set(names))
    return []


def synthesize(text: str, voice: str | None = None) -> bytes:
    """Synthesize cleaned text with Piper and return WAV bytes."""
    cleaned = clean_text_for_tts(text)
    if not cleaned:
        return b""
    payload = {
        "text": cleaned,
        "voice": voice or None,
        "response_format": "wav",
    }
    response = _session.post(
        f"{config.TTS_BASE_URL}/synthesize",
        json=payload,
        timeout=config.TTS_TIMEOUT,
    )
    response.raise_for_status()
    return response.content


# ---------------------------------------------------------------------------
# LLM clients
# ---------------------------------------------------------------------------
def resolve_openrouter_key(provided: str | None = None) -> str:
    """Prefer a key typed in the GUI, then the server environment key."""
    return (provided or config.OPENROUTER_API_KEY).strip()


def make_client(provider: str, api_key: str | None = None) -> OpenAI:
    """Create an OpenAI-compatible client for Ollama or OpenRouter."""
    if provider == "openrouter":
        key = resolve_openrouter_key(api_key)
        if not key:
            raise ValueError(
                "OpenRouter API key is not configured. "
                "Enter it in Settings or set OPENROUTER_API_KEY."
            )
        return OpenAI(
            base_url=config.OPENROUTER_BASE_URL,
            api_key=key,
            timeout=config.LLM_TIMEOUT,
            max_retries=0,
            default_headers={
                "HTTP-Referer": "https://localhost:8520",
                "X-Title": "AI Assistant",
            },
        )

    return OpenAI(
        base_url=config.LLM_URL,
        api_key="not-needed",
        timeout=config.LLM_TIMEOUT,
        max_retries=0,
    )


def list_models(provider: str, api_key: str | None = None) -> list[str]:
    """Return sorted model IDs for the selected provider."""
    client = make_client(provider, api_key)
    try:
        models = client.models.list().data
    finally:
        client.close()
    ids = [str(model.id) for model in models if getattr(model, "id", None)]
    return sorted(set(ids), key=str.lower)


def _sse(event: dict[str, Any]) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


def chat_events(
    *,
    message: str,
    model: str,
    provider: str,
    history: list[dict[str, Any]],
    system_prompt: str,
    tts_enabled: bool,
    voice: str | None,
    api_key: str | None = None,
) -> Iterator[str]:
    """Yield Server-Sent Events for one streaming chat completion.

    Events: ``delta`` (token), ``done`` (full text), ``audio`` (base64 WAV),
    ``warning`` (TTS problem) and ``error`` (LLM problem).
    """
    full_text = ""
    client: OpenAI | None = None

    try:
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": system_prompt or config.DEFAULT_SYSTEM_PROMPT,
            }
        ]
        for item in history[-config.HISTORY_LIMIT :]:
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": message})

        client = make_client(provider, api_key)
        stream = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7,
            stream=True,
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta.content
            if not delta:
                continue
            full_text += delta
            yield _sse({"type": "delta", "text": delta})
    except Exception as exc:  # noqa: BLE001 - surfaced to the browser as an event
        yield _sse({"type": "error", "message": str(exc)})
        return
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - close is best effort
                pass

    yield _sse({"type": "done", "text": full_text})

    if tts_enabled and full_text.strip():
        try:
            wav = synthesize(full_text, voice)
            if wav:
                yield _sse(
                    {
                        "type": "audio",
                        "format": "wav",
                        "audio": base64.b64encode(wav).decode("ascii"),
                    }
                )
        except Exception as exc:  # noqa: BLE001 - TTS must not break the chat
            yield _sse({"type": "warning", "message": f"TTS error: {exc}"})
