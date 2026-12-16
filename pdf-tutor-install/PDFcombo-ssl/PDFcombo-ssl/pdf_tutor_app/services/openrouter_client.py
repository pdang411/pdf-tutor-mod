import logging
from decimal import Decimal, InvalidOperation

import requests
from fastapi import HTTPException

from ..config import get_settings

logger = logging.getLogger(__name__)
_session = requests.Session()
_base_url = "https://openrouter.ai/api/v1"


def _headers() -> dict:
    key = get_settings().openrouter_api_key
    if not key:
        raise HTTPException(503, "OpenRouter API key is not configured.")
    return {"Authorization": f"Bearer {key}"}


def _request(method: str, path: str, timeout: float | None = None, **kwargs):
    headers = _headers()
    try:
        response = _session.request(
            method, f"{_base_url}/{path}", headers=headers,
            timeout=timeout if timeout is not None else get_settings().openrouter_timeout, **kwargs,
        )
        response.raise_for_status()
        return response.json()
    except requests.Timeout as error:
        raise HTTPException(504, "OpenRouter request timed out.") from error
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else None
        logger.warning("OpenRouter request failed with HTTP status %s", status)
        if status in (401, 403):
            raise HTTPException(502, "OpenRouter rejected the API key or access.") from error
        if status == 402:
            raise HTTPException(502, "OpenRouter reports insufficient credits.") from error
        if status == 429:
            raise HTTPException(502, "OpenRouter rate limit reached. Try again later.") from error
        raise HTTPException(502, f"OpenRouter request failed (HTTP {status or 'unknown'}).") from error
    except requests.RequestException as error:
        raise HTTPException(503, "OpenRouter is unreachable.") from error
    except ValueError as error:
        raise HTTPException(502, "OpenRouter returned invalid JSON.") from error


def check_openrouter() -> dict:
    if not get_settings().openrouter_api_key:
        return {"status": "not configured"}
    try:
        data = _request("GET", "key", timeout=5)
        if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
            raise HTTPException(502, "OpenRouter returned an invalid key response.")
        return {"status": "ok"}
    except HTTPException as error:
        return {"status": "unavailable", "error": error.detail}


def _price(value):
    try:
        price = Decimal(str(value))
        return price if price.is_finite() and price >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def list_models() -> list[dict]:
    data = _request("GET", "models")
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise HTTPException(502, "OpenRouter returned an invalid model list.")
    models = {}
    for model in data["data"]:
        if not isinstance(model, dict) or not isinstance(model.get("id"), str) or not model["id"].strip():
            continue
        architecture = model.get("architecture") or {}
        if not isinstance(architecture, dict):
            continue
        inputs, outputs = architecture.get("input_modalities"), architecture.get("output_modalities")
        if (isinstance(inputs, list) and "text" not in inputs) or (isinstance(outputs, list) and "text" not in outputs):
            continue
        pricing = model.get("pricing") or {}
        if not isinstance(pricing, dict):
            pricing = {}
        prompt, completion = _price(pricing.get("prompt")), _price(pricing.get("completion"))
        models[model["id"]] = {
            "id": model["id"],
            "prompt_per_million": str(prompt * 1000000) if prompt is not None else None,
            "completion_per_million": str(completion * 1000000) if completion is not None else None,
            "_price": prompt + completion if prompt is not None and completion is not None else Decimal("Infinity"),
        }
    if not models:
        raise HTTPException(502, "OpenRouter returned no text models.")
    ordered = sorted(models.values(), key=lambda item: (item["_price"], item["id"]))
    for model in ordered:
        del model["_price"]
    return ordered


def chat(messages: list[dict], model: str, temperature: float = 0.2, max_tokens: int = 8192) -> str:
    if not model or not model.strip():
        raise HTTPException(422, "Select an OpenRouter model.")
    data = _request("POST", "chat/completions", json={
        "model": model, "messages": messages, "temperature": temperature,
        "max_tokens": max_tokens, "stream": False,
    })
    try:
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Empty content")
        return content.strip()
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise HTTPException(502, "OpenRouter returned an invalid chat response.") from error
