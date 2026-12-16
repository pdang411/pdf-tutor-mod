import os

import requests


OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://192.168.1.16:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3-coder:latest")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").strip().lower()
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", os.getenv("OPENROUTER_DEFAULT_MODEL", "openai/gpt-4o-mini")).strip()


def _ollama_generate(prompt: str, system: str = "", temperature: float = 0.4, model: str | None = None, base_url: str | None = None) -> str:
    response = requests.post(
        f"{(base_url or OLLAMA_BASE_URL).rstrip('/')}/api/chat",
        json={
            "model": model or OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "options": {"temperature": temperature},
        },
        timeout=1800,
    )
    response.raise_for_status()
    return response.json()["message"]["content"]


def _openrouter_generate(prompt: str, system: str = "", temperature: float = 0.4, model: str | None = None, api_key: str | None = None, base_url: str | None = None) -> str:
    key = (api_key or OPENROUTER_API_KEY).strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not configured.")
    response = requests.post(
        f"{(base_url or OPENROUTER_BASE_URL).rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": model or OPENROUTER_MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "stream": False,
        },
        timeout=1800,
    )
    response.raise_for_status()
    data = response.json()
    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("OpenRouter returned an empty response.")
    return content


def ollama_generate(prompt: str, system: str = "", temperature: float = 0.4, provider: str | None = None, model: str | None = None, api_key: str | None = None, base_url: str | None = None):
    selected = (provider or LLM_PROVIDER or "ollama").strip().lower()
    if selected == "openrouter":
        return _openrouter_generate(prompt, system=system, temperature=temperature, model=model, api_key=api_key, base_url=base_url)
    return _ollama_generate(prompt, system=system, temperature=temperature, model=model, base_url=base_url)


# Backwards-compatible alias (previous revision used generate).
generate = ollama_generate
