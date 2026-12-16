import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from quiz_app.db import connect, initialize
from quiz_app.main import app


def _card(index: int) -> dict:
    return {
        "card_id": f"card{index}",
        "position": index,
        "front": f"Question {index}",
        "back": f"Answer {index}",
        "explanation": "",
        "source_page_start": None,
        "source_page_end": None,
        "source_excerpt": "",
    }


class QuizManagementTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            "QUIZ_DATABASE_PATH": str(root / "data" / "quiz.sqlite3"),
            "SHARED_FLASHCARD_DIR": str(root / "shared"),
        })
        self.environment.start()
        initialize()
        db = connect()
        try:
            deck = {
                "schema_version": 1, "deck_id": "demo", "title": "Demo",
                "created_at": "now", "updated_at": "now",
                "source": {"document_name": "demo.pdf", "document_sha256": "", "scope": "generated"},
                "cards": [_card(index) for index in range(3)],
            }
            db.execute(
                "INSERT INTO decks(id,title,digest,data) VALUES(?,?,?,?)",
                ("demo", "Demo", "test", json.dumps(deck)),
            )
            db.execute(
                """INSERT INTO sessions(id,deck_id,title,cards,policy,created_at)
                   VALUES('saved','demo','Demo','[]','exam','now')"""
            )
            db.commit()
        finally:
            db.close()

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def test_list_delete_and_reorder_cards(self):
        with TestClient(app) as client:
            cards = client.get("/api/decks/demo/cards").json()
            self.assertEqual([card["card_id"] for card in cards], ["card0", "card1", "card2"])
            deleted = client.delete("/api/decks/demo/cards/card1")
            self.assertEqual(deleted.json()["remaining"], 2)
            self.assertEqual(
                [card["card_id"] for card in client.get("/api/decks/demo/cards").json()],
                ["card0", "card2"],
            )
            moved = client.post("/api/decks/demo/cards/card2/move", json={"direction": "up"})
            self.assertEqual(moved.status_code, 200)
            self.assertEqual(
                [card["card_id"] for card in client.get("/api/decks/demo/cards").json()],
                ["card2", "card0"],
            )

    def test_delete_deck_keeps_saved_session(self):
        with TestClient(app) as client:
            self.assertEqual(client.delete("/api/decks/demo").status_code, 200)
            self.assertEqual(client.get("/api/decks").json(), [])
            self.assertEqual(
                [item["id"] for item in client.get("/api/sessions").json()], ["saved"]
            )


if __name__ == "__main__":
    unittest.main()
