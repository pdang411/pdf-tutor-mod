from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .api import documents, flashcards, health, legacy, tutor, voice
from .config import get_settings
from .db import initialize_database


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    initialize_database(settings.database_path)
    yield


app = FastAPI(title="PDF Flashcard Tutor", lifespan=lifespan)
app.include_router(health.router, prefix="/api")
app.include_router(documents.router, prefix="/api")
app.include_router(flashcards.router, prefix="/api")
app.include_router(tutor.router, prefix="/api")
app.include_router(voice.router, prefix="/api")
app.include_router(legacy.router, prefix="/api")
app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "static", html=True), name="static")
