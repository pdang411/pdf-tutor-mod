import json
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..db import get_connection
from ..services.flashcard_service import generate_cards, is_duplicate_front

router = APIRouter(tags=["flashcards"])


def _now():
    return datetime.now(timezone.utc).isoformat()


class DeckInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    document_id: str | None = None
    source_scope: str = "manual"


class CardInput(BaseModel):
    front: str = Field(min_length=1, max_length=4000)
    back: str = Field(min_length=1, max_length=8000)
    source_page_start: int | None = Field(default=None, ge=1)
    source_page_end: int | None = Field(default=None, ge=1)
    source_excerpt: str = Field(default="", max_length=1000)


class CardPatch(BaseModel):
    front: str | None = Field(default=None, min_length=1, max_length=4000)
    back: str | None = Field(default=None, min_length=1, max_length=8000)


class GenerateInput(BaseModel):
    document_id: str | None = None
    deck_id: str | None = None
    selected_text: str | None = Field(default=None, max_length=20000)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    count: int = Field(default=10, ge=1, le=30)
    difficulty: str = "standard"
    title: str | None = Field(default=None, max_length=200)
    provider: Literal["ollama", "openrouter"] = "ollama"
    model: str | None = Field(default=None, max_length=256)


class ReviewInput(BaseModel):
    rating: str
    elapsed_ms: int | None = Field(default=None, ge=0)
    response_text: str = Field(default="", max_length=4000)


@router.get("/decks")
def list_decks(db=Depends(get_connection)):
    rows = db.execute(
        """SELECT d.*, COUNT(c.id) AS card_count FROM decks d
           LEFT JOIN cards c ON c.deck_id = d.id
           GROUP BY d.id ORDER BY d.updated_at DESC"""
    ).fetchall()
    return [dict(row) for row in rows]


@router.post("/decks")
def create_deck(body: DeckInput, db=Depends(get_connection)):
    if body.document_id and not db.execute(
        "SELECT 1 FROM documents WHERE id = ?", (body.document_id,)
    ).fetchone():
        raise HTTPException(404, "Document not found.")
    deck_id, timestamp = uuid.uuid4().hex, _now()
    db.execute(
        """INSERT INTO decks(id, document_id, title, source_scope, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (deck_id, body.document_id, body.title.strip(), body.source_scope, timestamp, timestamp),
    )
    return {"id": deck_id, "title": body.title.strip(), "card_count": 0}


@router.get("/decks/{deck_id}")
def get_deck(deck_id: str, db=Depends(get_connection)):
    deck = db.execute("SELECT * FROM decks WHERE id = ?", (deck_id,)).fetchone()
    if deck is None:
        raise HTTPException(404, "Deck not found.")
    cards = db.execute(
        """SELECT c.*, (SELECT rating FROM review_events r
           WHERE r.card_id = c.id ORDER BY reviewed_at DESC LIMIT 1) AS last_rating
           FROM cards c WHERE c.deck_id = ? ORDER BY c.position, c.created_at""",
        (deck_id,),
    ).fetchall()
    return {"deck": dict(deck), "cards": [dict(card) for card in cards]}


@router.delete("/decks/{deck_id}")
def delete_deck(deck_id: str, db=Depends(get_connection)):
    cursor = db.execute("DELETE FROM decks WHERE id = ?", (deck_id,))
    if cursor.rowcount == 0:
        raise HTTPException(404, "Deck not found.")
    return {"deleted": True}


def _insert_card(db, deck_id: str, card: CardInput, position: int):
    card_id, timestamp = uuid.uuid4().hex, _now()
    db.execute(
        """INSERT INTO cards
           (id, deck_id, front, back, source_page_start, source_page_end,
            source_excerpt, position, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            card_id, deck_id, card.front.strip(), card.back.strip(),
            card.source_page_start, card.source_page_end, card.source_excerpt,
            position, timestamp, timestamp,
        ),
    )
    return card_id


@router.post("/decks/{deck_id}/cards")
def add_card(deck_id: str, body: CardInput, db=Depends(get_connection)):
    deck = db.execute("SELECT id FROM decks WHERE id = ?", (deck_id,)).fetchone()
    if deck is None:
        raise HTTPException(404, "Deck not found.")
    position = db.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 FROM cards WHERE deck_id = ?",
        (deck_id,),
    ).fetchone()[0]
    card_id = _insert_card(db, deck_id, body, position)
    db.execute("UPDATE decks SET updated_at = ? WHERE id = ?", (_now(), deck_id))
    return {"id": card_id}


@router.patch("/cards/{card_id}")
def update_card(card_id: str, body: CardPatch, db=Depends(get_connection)):
    updates = body.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(422, "Provide front or back to update.")
    if any(value is None for value in updates.values()):
        raise HTTPException(422, "Card fields cannot be null.")
    updates["updated_at"] = _now()
    assignments = ", ".join(f"{key} = ?" for key in updates)
    cursor = db.execute(
        f"UPDATE cards SET {assignments} WHERE id = ?",
        [*updates.values(), card_id],
    )
    if cursor.rowcount == 0:
        raise HTTPException(404, "Card not found.")
    db.execute(
        "UPDATE decks SET updated_at = ? WHERE id = (SELECT deck_id FROM cards WHERE id = ?)",
        (_now(), card_id),
    )
    return {"updated": True}


@router.delete("/cards/{card_id}")
def delete_card(card_id: str, db=Depends(get_connection)):
    cursor = db.execute("DELETE FROM cards WHERE id = ?", (card_id,))
    if cursor.rowcount == 0:
        raise HTTPException(404, "Card not found.")
    return {"deleted": True}


@router.post("/cards/{card_id}/review")
def review_card(card_id: str, body: ReviewInput, db=Depends(get_connection)):
    if body.rating not in {"known", "again"}:
        raise HTTPException(422, "Rating must be known or again.")
    card = db.execute(
        "SELECT front, back FROM cards WHERE id = ?", (card_id,)
    ).fetchone()
    if card is None:
        raise HTTPException(404, "Card not found.")
    event_id = uuid.uuid4().hex
    db.execute(
        """INSERT INTO review_events
           (id, card_id, card_front, card_back, rating, reviewed_at, elapsed_ms,
            response_text)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            event_id, card_id, card["front"], card["back"], body.rating,
            _now(), body.elapsed_ms, body.response_text,
        ),
    )
    return {"id": event_id, "rating": body.rating}


@router.post("/flashcards/generate")
def generate_flashcards(body: GenerateInput, db=Depends(get_connection)):
    deck = None
    document_id = body.document_id
    if body.deck_id:
        found = db.execute("SELECT * FROM decks WHERE id = ?", (body.deck_id,)).fetchone()
        if found is not None:
            deck = found
            document_id = body.document_id or found["document_id"]
        # A deleted deck ID from an old browser tab is treated as a new deck
        # request instead of failing both Ollama and OpenRouter generation.
    if not body.selected_text and not document_id:
        raise HTTPException(422, "Provide selected text or a document_id.")

    pages = []
    if body.selected_text:
        pages = [(body.page_start, body.selected_text)]
    else:
        document = db.execute(
            "SELECT page_count FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if document is None:
            raise HTTPException(404, "Document not found.")
        start = body.page_start or 1
        end = body.page_end or (
            document["page_count"] if body.page_start is None else start
        )
        if start > end or end > document["page_count"]:
            raise HTTPException(422, "Page range is invalid.")
        pages = [
            (row["page_number"], row["extracted_text"])
            for row in db.execute(
                """SELECT page_number, extracted_text FROM document_pages
                   WHERE document_id = ? AND page_number BETWEEN ? AND ?
                   ORDER BY page_number""",
                (document_id, start, end),
            )
        ]
    if body.provider == "openrouter" and not (body.model and body.model.strip()):
        raise HTTPException(422, "Select an OpenRouter model.")
    generated = generate_cards(pages, body.count, body.difficulty, body.provider, body.model)
    if deck is None:
        deck_id, timestamp = uuid.uuid4().hex, _now()
        title = body.title or "Generated cards"
        db.execute(
            """INSERT INTO decks(id, document_id, title, source_scope, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (deck_id, document_id, title, "generated", timestamp, timestamp),
        )
    else:
        deck_id = deck["id"]
    current_count = db.execute(
        "SELECT COUNT(*) FROM cards WHERE deck_id = ?", (deck_id,)
    ).fetchone()[0]
    existing_fronts = [
        row["front"]
        for row in db.execute("SELECT front FROM cards WHERE deck_id = ?", (deck_id,))
    ]
    created = []
    for card in generated:
        if is_duplicate_front(card["front"], existing_fronts):
            continue
        model = CardInput(**card)
        card_id = _insert_card(db, deck_id, model, current_count + len(created))
        created.append({"id": card_id, **card})
        existing_fronts.append(card["front"])
    db.execute("UPDATE decks SET updated_at = ? WHERE id = ?", (_now(), deck_id))
    return {"deck_id": deck_id, "cards": created}
