import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    data_dir: Path
    database_path: Path
    max_upload_bytes: int
    ollama_base_url: str
    ollama_model: str
    ollama_timeout: float
    openrouter_api_key: str
    openrouter_timeout: float
    flashcard_max_tokens: int
    flashcard_timeout: float
    tts_base_url: str
    tts_timeout: float
    tts_max_chars: int
    ocr_enabled: bool
    tesseract_path: str


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    data_dir = Path(os.getenv("APP_DATA_DIR", "/app/data"))
    database_path = Path(
        os.getenv("DATABASE_PATH", str(data_dir / "flashcard_tutor.sqlite3"))
    )
    settings = Settings(
        host=os.getenv("APP_HOST", "0.0.0.0"),
        port=int(os.getenv("APP_PORT", "8535")),
        data_dir=data_dir,
        database_path=database_path,
        max_upload_bytes=int(os.getenv("MAX_UPLOAD_MB", "500")) * 1024 * 1024,
        ollama_base_url=os.getenv(
            "OLLAMA_BASE_URL", "http://192.168.1.16:11434/v1"
        ).rstrip("/"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen3-coder:latest"),
        ollama_timeout=float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "600")),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        openrouter_timeout=float(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "600")),
        flashcard_max_tokens=int(os.getenv("FLASHCARD_MAX_TOKENS", "12288")),
        flashcard_timeout=float(os.getenv("FLASHCARD_TIMEOUT_SECONDS", "600")),
        tts_base_url=os.getenv("TTS_BASE_URL", "http://piper-tts:5000").rstrip("/"),
        tts_timeout=float(os.getenv("TTS_TIMEOUT_SECONDS", "180")),
        tts_max_chars=int(os.getenv("TTS_MAX_CHARS", "2000")),
        ocr_enabled=os.getenv("OCR_ENABLED", "false").strip().lower() == "true",
        tesseract_path=os.getenv("TESSERACT_PATH", ""),
    )
    for label, url in (
        ("OLLAMA_BASE_URL", settings.ollama_base_url),
        ("TTS_BASE_URL", settings.tts_base_url),
    ):
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"{label} must be a valid HTTP(S) URL.")
    if not 1 <= settings.port <= 65535:
        raise ValueError("APP_PORT must be between 1 and 65535.")
    if settings.max_upload_bytes <= 0 or settings.tts_max_chars <= 0 or settings.flashcard_max_tokens <= 0:
        raise ValueError("MAX_UPLOAD_MB, TTS_MAX_CHARS, and FLASHCARD_MAX_TOKENS must be positive.")
    if (
        settings.ollama_timeout <= 0
        or settings.openrouter_timeout <= 0
        or settings.flashcard_timeout <= 0
        or settings.tts_timeout <= 0
    ):
        raise ValueError(
            "OLLAMA_TIMEOUT_SECONDS, OPENROUTER_TIMEOUT_SECONDS, "
            "FLASHCARD_TIMEOUT_SECONDS, and TTS_TIMEOUT_SECONDS must be positive."
        )
    if not settings.ollama_model.strip():
        raise ValueError("OLLAMA_MODEL cannot be empty.")
    return settings
