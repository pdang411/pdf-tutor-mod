import logging
import time
import uuid

import requests
from fastapi import HTTPException

from ..config import get_settings

logger = logging.getLogger(__name__)
_session = requests.Session()


def _url(path: str) -> str:
    return f"{get_settings().ollama_base_url.rstrip('/')}/{path.lstrip('/')}"


def check_ollama() -> dict:
    settings = get_settings()
    try:
        server_url = settings.ollama_base_url
        if server_url.endswith("/v1"):
            server_url = server_url[:-3]
        response = _session.get(
            f"{server_url.rstrip('/')}/api/tags",
            timeout=min(settings.ollama_timeout, 5),
        )
        response.raise_for_status()
        data = response.json()
        models = data.get("models", data.get("data", []))
        model_ids = [
            model.get("name") or model.get("id")
            for model in models
            if isinstance(model, dict)
        ]
        return {
            "status": "ok" if settings.ollama_model in model_ids else "degraded",
            "model": settings.ollama_model,
            "available_models": model_ids,
            "model_configured": settings.ollama_model in model_ids,
        }
    except (requests.RequestException, ValueError) as error:
        return {
            "status": "unreachable",
            "model": settings.ollama_model,
            "model_configured": False,
            "error": str(error),
        }


def list_ollama_models() -> list[str]:
    settings = get_settings()
    server_url = settings.ollama_base_url
    if server_url.endswith("/v1"):
        server_url = server_url[:-3]
    response = _session.get(
        f"{server_url.rstrip('/')}/api/tags",
        timeout=min(settings.ollama_timeout, 5),
    )
    response.raise_for_status()
    data = response.json()
    models = data.get("models", data.get("data", []))
    return sorted({
        str(model.get("name") or model.get("id")).strip()
        for model in models
        if isinstance(model, dict) and (model.get("name") or model.get("id"))
    })


def ollama_model_choices(installed: list[str] | None = None) -> list[str]:
    configured = get_settings().ollama_model.strip()
    choices = [configured] if configured else []
    for model in installed or list_ollama_models():
        if model not in choices:
            choices.append(model)
    return choices


def chat(messages: list[dict], temperature: float = 0.2,
         max_tokens: int = 8192, model: str | None = None,
         timeout: float | None = None) -> str:
    settings = get_settings()
    selected_model = (model or "").strip() or settings.ollama_model
    request_timeout = timeout if timeout is not None else settings.ollama_timeout
    request_id = uuid.uuid4().hex
    started = time.monotonic()
    try:
        response = _session.post(
            _url("chat/completions"),
            json={
                "model": selected_model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": False,
            },
            timeout=request_timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Ollama returned an empty message.")
        logger.info(
            "Ollama request=%s status=%s duration_ms=%d",
            request_id,
            response.status_code,
            int((time.monotonic() - started) * 1000),
        )
        return content.strip()
    except requests.Timeout as error:
        logger.warning(
            "Ollama request=%s timed out duration_ms=%d",
            request_id,
            int((time.monotonic() - started) * 1000),
        )
        raise HTTPException(504, "Ollama request timed out.") from error
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else "unknown"
        detail = "Ollama rejected the request"
        if error.response is not None:
            try:
                detail = error.response.json().get("error", detail)
            except ValueError:
                detail = error.response.text[:500] or detail
        if "model" in str(detail).lower() and "not found" in str(detail).lower():
            detail = (
                f"Ollama model '{selected_model}' is unavailable. "
                "Install or select that exact model tag; no fallback is used."
            )
        logger.warning(
            "Ollama request=%s status=%s duration_ms=%d",
            request_id,
            status,
            int((time.monotonic() - started) * 1000),
        )
        raise HTTPException(502, str(detail)) from error
    except requests.RequestException as error:
        raise HTTPException(503, "Ollama is unreachable.") from error
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise HTTPException(502, "Ollama returned an invalid chat response.") from error
