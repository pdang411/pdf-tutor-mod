import sqlite3
from pathlib import Path
from typing import Iterator

from .config import get_settings


SCHEMA_VERSION = 1


def connect(database_path: Path | None = None) -> sqlite3.Connection:
    path = database_path or get_settings().database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def initialize_database(database_path: Path | None = None) -> None:
    db = connect(database_path)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema {version} is newer than supported {SCHEMA_VERSION}"
            )
        if version == 0:
            db.executescript(
                """
                CREATE TABLE documents (
                    id TEXT PRIMARY KEY,
                    original_name TEXT NOT NULL,
                    stored_path TEXT NOT NULL UNIQUE,
                    sha256 TEXT NOT NULL UNIQUE,
                    file_size INTEGER NOT NULL,
                    page_count INTEGER NOT NULL,
                    toc_json TEXT NOT NULL DEFAULT '[]',
                    extracted_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    extraction_version INTEGER NOT NULL
                );
                CREATE TABLE document_pages (
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    page_number INTEGER NOT NULL CHECK(page_number > 0),
                    extracted_text TEXT NOT NULL,
                    extraction_method TEXT NOT NULL DEFAULT 'pymupdf',
                    text_hash TEXT NOT NULL,
                    PRIMARY KEY(document_id, page_number)
                );
                CREATE TABLE decks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
                    title TEXT NOT NULL,
                    source_scope TEXT NOT NULL DEFAULT 'manual',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX decks_document_id_idx ON decks(document_id);
                CREATE TABLE cards (
                    id TEXT PRIMARY KEY,
                    deck_id TEXT NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
                    front TEXT NOT NULL,
                    back TEXT NOT NULL,
                    source_page_start INTEGER,
                    source_page_end INTEGER,
                    source_excerpt TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX cards_deck_id_idx ON cards(deck_id);
                CREATE TABLE review_events (
                    id TEXT PRIMARY KEY,
                    card_id TEXT REFERENCES cards(id) ON DELETE SET NULL,
                    card_front TEXT NOT NULL,
                    card_back TEXT NOT NULL,
                    rating TEXT NOT NULL CHECK(rating IN ('known', 'again')),
                    reviewed_at TEXT NOT NULL,
                    elapsed_ms INTEGER,
                    response_text TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX review_events_card_id_idx ON review_events(card_id);
                CREATE TABLE tutor_sessions (
                    id TEXT PRIMARY KEY,
                    document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE tutor_messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    source_pages_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX tutor_messages_session_id_idx
                    ON tutor_messages(session_id);
                PRAGMA user_version = 1;
                """
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_connection() -> Iterator[sqlite3.Connection]:
    db = connect()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
