import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from deck_exchange import Deck, DeckCard, DeckSource, export_deck
from pdf_tutor_app.api import documents, flashcards, health, legacy, tutor, voice
from pdf_tutor_app.config import get_settings
from pdf_tutor_app.db import get_connection, initialize_database


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    initialize_database(settings.database_path)
    yield


app = FastAPI(title="Flashcard Generator", lifespan=lifespan)
for router in (health.router, documents.router, flashcards.router, legacy.router, tutor.router, voice.router):
    app.include_router(router, prefix="/api")


@app.post("/api/decks/{deck_id}/export")
def approve_and_export(deck_id: str, db=Depends(get_connection)):
    row = db.execute(
        """SELECT d.*, p.original_name, p.sha256 FROM decks d
           LEFT JOIN documents p ON p.id=d.document_id WHERE d.id=?""", (deck_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Deck not found.")
    cards = db.execute("SELECT * FROM cards WHERE deck_id=? ORDER BY position, created_at", (deck_id,)).fetchall()
    try:
        deck = Deck(
            schema_version=1, deck_id=row["id"], title=row["title"],
            created_at=row["created_at"], updated_at=row["updated_at"],
            source=DeckSource(document_name=row["original_name"] or "", document_sha256=row["sha256"] or "", scope=row["source_scope"]),
            cards=[DeckCard(card_id=c["id"], position=c["position"], front=c["front"], back=c["back"],
                            source_page_start=c["source_page_start"], source_page_end=c["source_page_end"],
                            source_excerpt=c["source_excerpt"]) for c in cards],
        )
        digest = export_deck(Path(os.getenv("SHARED_FLASHCARD_DIR", "/workspace/flashcard")), deck)
    except (ValueError, ValidationError, OSError) as error:
        raise HTTPException(422, f"Could not export deck: {error}") from error
    return {"deck_id": deck_id, "sha256": digest, "exported_at": datetime.now(timezone.utc).isoformat()}


app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "static", html=True), name="static")
