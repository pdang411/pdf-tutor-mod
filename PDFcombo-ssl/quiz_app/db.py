import os
import sqlite3
from pathlib import Path


def connect():
    path = Path(os.getenv("QUIZ_DATABASE_PATH", "/app/data/pdf_tutor.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db


def initialize():
    db = connect()
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS decks (
              id TEXT PRIMARY KEY, title TEXT NOT NULL, digest TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, deck_id TEXT NOT NULL, title TEXT NOT NULL,
              cards TEXT NOT NULL, policy TEXT NOT NULL, current_index INTEGER NOT NULL DEFAULT 0,
              panel_visible INTEGER NOT NULL DEFAULT 1, revealed INTEGER NOT NULL DEFAULT 0,
              finished INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS answers (
              session_id TEXT NOT NULL REFERENCES sessions(id), card_index INTEGER NOT NULL,
              response TEXT NOT NULL, correct INTEGER NOT NULL, skipped INTEGER NOT NULL,
              elapsed_ms INTEGER, PRIMARY KEY(session_id, card_index)
            );
            CREATE TABLE IF NOT EXISTS answer_retries (
              session_id TEXT NOT NULL, card_index INTEGER NOT NULL,
              response TEXT NOT NULL, correct INTEGER NOT NULL,
              PRIMARY KEY(session_id, card_index),
              FOREIGN KEY(session_id, card_index) REFERENCES answers(session_id, card_index)
            );
        """)
        db.commit()
    finally:
        db.close()


def connection():
    db = connect()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
