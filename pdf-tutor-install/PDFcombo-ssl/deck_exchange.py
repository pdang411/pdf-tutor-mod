import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
MAX_BYTES = 16 * 1024 * 1024


class DeckSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_name: str = Field(default="", max_length=500)
    document_sha256: str = Field(default="", max_length=64)
    scope: str = Field(default="", max_length=100)


class DeckCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    position: int = Field(ge=0)
    front: str = Field(min_length=1, max_length=4000)
    back: str = Field(min_length=1, max_length=8000)
    explanation: str = Field(default="", max_length=8000)
    source_page_start: int | None = Field(default=None, ge=1)
    source_page_end: int | None = Field(default=None, ge=1)
    source_excerpt: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_pages(self):
        if self.source_page_start and self.source_page_end and self.source_page_end < self.source_page_start:
            raise ValueError("Invalid source page range")
        if not self.front.strip() or not self.back.strip():
            raise ValueError("Card text cannot be blank")
        return self


class Deck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    deck_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    title: str = Field(min_length=1, max_length=200)
    created_at: str = Field(min_length=1, max_length=100)
    updated_at: str = Field(min_length=1, max_length=100)
    source: DeckSource
    cards: list[DeckCard] = Field(min_length=1, max_length=10000)

    @model_validator(mode="after")
    def unique_cards(self):
        if len({card.card_id for card in self.cards}) != len(self.cards):
            raise ValueError("Duplicate card IDs")
        return self


def _safe_deck_dir(root: Path, deck_id: str) -> Path:
    if not IDENTIFIER.fullmatch(deck_id):
        raise ValueError("Invalid deck ID")
    for path in (root, root / "decks", root / "decks" / deck_id):
        if path.is_symlink():
            raise ValueError("Symbolic links are not allowed")
    return root / "decks" / deck_id


def _read_regular(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Deck file is missing or is a symbolic link")
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Deck file exceeds size limit")
    return content


def load_deck(root: Path, deck_id: str) -> tuple[Deck, str]:
    directory = _safe_deck_dir(root, deck_id)
    data = _read_regular(directory / "deck.json", MAX_BYTES)
    manifest = json.loads(_read_regular(directory / "manifest.json", 4096))
    digest = hashlib.sha256(data).hexdigest()
    if manifest != {"schema_version": 1, "deck_id": deck_id, "sha256": digest}:
        raise ValueError("Deck manifest or hash does not match")
    deck = Deck.model_validate_json(data)
    if deck.deck_id != deck_id:
        raise ValueError("Deck ID does not match its directory")
    return deck, digest


class ApprovedManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format_version: Literal[1]
    deck_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    title: str = Field(min_length=1, max_length=200)
    status: Literal["approved"]
    card_count: int = Field(ge=1, le=10000)
    created_at: str = Field(min_length=1, max_length=100)


class ApprovedCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    front: str = Field(min_length=1, max_length=4000)
    back: str = Field(min_length=1, max_length=8000)
    explanation: str = Field(default="", max_length=8000)
    source_page_start: int | None = Field(default=None, ge=1)
    source_page_end: int | None = Field(default=None, ge=1)
    source_excerpt: str = Field(default="", max_length=1000)


class ApprovedCards(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cards: list[ApprovedCard] = Field(min_length=1, max_length=10000)


def load_approved_deck(root: Path, deck_id: str) -> tuple[Deck, str]:
    if not IDENTIFIER.fullmatch(deck_id) or root.is_symlink() or (root / deck_id).is_symlink():
        raise ValueError("Invalid deck ID or symbolic link")
    directory = root / deck_id
    manifest_data = _read_regular(directory / "manifest.json", 4096)
    card_data = _read_regular(directory / "cards.json", MAX_BYTES)
    manifest = ApprovedManifest.model_validate_json(manifest_data)
    cards = ApprovedCards.model_validate_json(card_data).cards
    if manifest.deck_id != deck_id or manifest.card_count != len(cards):
        raise ValueError("Deck ID or card count does not match manifest")
    deck = Deck(schema_version=1, deck_id=deck_id, title=manifest.title,
                created_at=manifest.created_at, updated_at=manifest.created_at,
                source=DeckSource(scope="approved-import"),
                cards=[DeckCard(card_id=card.id, position=i, front=card.front, back=card.back,
                                explanation=card.explanation, source_page_start=card.source_page_start,
                                source_page_end=card.source_page_end, source_excerpt=card.source_excerpt)
                       for i, card in enumerate(cards)])
    return deck, hashlib.sha256(manifest_data + b"\0" + card_data).hexdigest()


def export_deck(root: Path, deck: Deck) -> str:
    directory = _safe_deck_dir(root, deck.deck_id)
    directory.mkdir(parents=True, exist_ok=True)
    data = deck.model_dump_json(indent=2).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Deck exceeds size limit")
    Deck.model_validate_json(data)
    digest = hashlib.sha256(data).hexdigest()
    manifest = json.dumps({"schema_version": 1, "deck_id": deck.deck_id, "sha256": digest}).encode()
    for name, content in (("deck.json", data), ("manifest.json", manifest)):
        target = directory / name
        if target.is_symlink():
            raise ValueError("Symbolic links are not allowed")
        fd, temporary = tempfile.mkstemp(prefix=".export-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    load_deck(root, deck.deck_id)
    return digest
