from fastapi import APIRouter

from ..config import get_settings
from ..services.ollama_client import check_ollama, ollama_model_choices
from ..services.openrouter_client import check_openrouter, list_models
from ..services.piper_client import health as piper_health

router = APIRouter()


@router.get("/health")
def health():
    settings = get_settings()
    ollama = check_ollama()
    openrouter = check_openrouter()
    try:
        piper = piper_health()
        piper_status = piper.get("status", "unknown")
    except Exception as error:
        piper = {"status": "unreachable", "error": str(error)}
        piper_status = "unreachable"
    return {
        "status": "ok",
        "ollama": ollama,
        "openrouter": openrouter,
        "piper": {"status": piper_status},
        "ocr_enabled": settings.ocr_enabled,
        "generation_timeout_seconds": settings.flashcard_timeout,
    }


@router.get("/ollama/models")
def ollama_models():
    return ollama_model_choices()


@router.get("/openrouter/models")
def openrouter_models():
    return list_models()
