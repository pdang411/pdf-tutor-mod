import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from openpyxl import Workbook

from deck_exchange import Deck, DeckCard, DeckSource, export_deck, load_deck
from flash_gen_app.main import app as generator
from pdf_tutor_app.config import get_settings
from quiz_app.main import app as quiz


def sample_deck():
    return Deck(schema_version=1, deck_id="deck123", title="Example",
                created_at="2026-01-01", updated_at="2026-01-01",
                source=DeckSource(document_name="example.pdf", scope="page"),
                cards=[DeckCard(card_id="card123", position=0, front="Question?", back="Secret answer")])


class DeckExchangeTests(unittest.TestCase):
    def test_roundtrip_hash_and_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = sample_deck()
            digest = export_deck(root, expected)
            actual, actual_digest = load_deck(root, expected.deck_id)
            self.assertEqual(actual, expected)
            self.assertEqual(digest, actual_digest)
            (root / "decks" / expected.deck_id / "deck.json").write_text("{}")
            with self.assertRaises(ValueError):
                load_deck(root, expected.deck_id)
            with self.assertRaises(ValueError):
                load_deck(root, "../escape")

    def test_duplicate_ids_rejected(self):
        data = sample_deck().model_dump()
        data["cards"].append(data["cards"][0])
        with self.assertRaises(ValueError):
            Deck.model_validate(data)


class SplitIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            "APP_DATA_DIR": str(self.root / "generator"),
            "DATABASE_PATH": str(self.root / "generator" / "flash_gen.sqlite3"),
            "QUIZ_DATABASE_PATH": str(self.root / "quiz" / "quiz.sqlite3"),
            "SHARED_FLASHCARD_DIR": str(self.root / "shared"),
        })
        self.environment.start()
        get_settings.cache_clear()

    def tearDown(self):
        get_settings.cache_clear()
        self.environment.stop()
        self.temporary.cleanup()

    def test_quiz_static_files_are_revalidated(self):
        with TestClient(quiz) as client:
            for path in ("/", "/index.html", "/app.js", "/style.css", "/speech_input.js"):
                response = client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-cache")

    def test_flashcard_provider_selection_and_openrouter_repair(self):
        from pdf_tutor_app.services import openrouter_client

        invalid = Mock()
        invalid.json.return_value = {"choices": [{"message": {"content": "not JSON"}}]}
        repaired = Mock()
        repaired.json.return_value = {"choices": [{"message": {"content":
            '{"cards":[{"front":"Question?","back":"Answer","source_page_start":1,"source_page_end":1}]}'
        }}]}
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            get_settings.cache_clear()
            with TestClient(generator) as client:
                source = {"selected_text": "Sample text", "page_start": 1, "count": 1}
                missing = client.post("/api/flashcards/generate", json={**source, "provider": "openrouter"})
                self.assertEqual(missing.status_code, 422)
                self.assertEqual(client.post("/api/flashcards/generate", json={**source, "provider": "invalid"}).status_code, 422)
                with patch.object(openrouter_client._session, "request", side_effect=[invalid, repaired]) as request:
                    result = client.post("/api/flashcards/generate", json={
                        **source, "provider": "openrouter", "model": "example/model",
                    })
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["cards"][0]["back"], "Answer")
                self.assertEqual(request.call_count, 2)
                for call in request.call_args_list:
                    self.assertEqual(call.kwargs["json"]["model"], "example/model")
                    self.assertEqual(call.args[1], "https://openrouter.ai/api/v1/chat/completions")
                with patch("pdf_tutor_app.services.flashcard_service.chat", return_value=
                    '{"cards":[{"front":"Local?","back":"Yes"}]}') as local:
                    result = client.post("/api/flashcards/generate", json=source)
                self.assertEqual(result.status_code, 200, result.text)
                local.assert_called_once()

    def test_generator_export_and_quiz_session(self):
        with TestClient(generator) as gen:
            deck_id = gen.post("/api/decks", json={"title": "Sample"}).json()["id"]
            gen.post(f"/api/decks/{deck_id}/cards", json={"front": "Question?", "back": "Hidden answer"})
            self.assertFalse((self.root / "shared" / "decks" / deck_id).exists())
            self.assertEqual(gen.post(f"/api/decks/{deck_id}/export").status_code, 200)
            with TestClient(quiz) as client:
                self.assertEqual(len(client.get("/api/available-decks").json()), 1)
                self.assertEqual(client.post(f"/api/import/{deck_id}").status_code, 200)
                self.assertEqual(client.post(f"/api/import/{deck_id}").status_code, 200)
                session = client.post("/api/sessions", json={"deck_id": deck_id}).json()["id"]
                data = client.get(f"/api/sessions/{session}").json()
                self.assertTrue(data["panel_visible"])
                self.assertNotIn("Hidden answer", json.dumps(data))
                data = client.post(f"/api/sessions/{session}/action", json={"action": "toggle_card"}).json()
                self.assertFalse(data["panel_visible"])
                self.assertEqual(data["question"], "Question?")
                data = client.post(f"/api/sessions/{session}/answer", json={"response": "hidden answer"}).json()
                self.assertTrue(data["feedback"]["correct"])
                self.assertNotIn("answer", data)
                data = client.post(f"/api/sessions/{session}/action", json={"action": "reveal"}).json()
                self.assertEqual(data["answer"], "Hidden answer")
                data = client.post(f"/api/sessions/{session}/action", json={"action": "next"}).json()
                self.assertTrue(data["finished"])
                self.assertEqual(data["score"], 1)
            with TestClient(quiz) as client:
                self.assertTrue(client.get(f"/api/sessions/{session}").json()["finished"])
            card = gen.get(f"/api/decks/{deck_id}").json()["cards"][0]
            gen.patch(f"/api/cards/{card['id']}", json={"back": "New answer"})
            gen.post(f"/api/decks/{deck_id}/export")
            with TestClient(quiz) as client:
                self.assertEqual(client.post(f"/api/import/{deck_id}").status_code, 409)
                self.assertEqual(client.post(f"/api/import/{deck_id}?confirm_update=true").status_code, 200)
                self.assertTrue(client.get(f"/api/sessions/{session}").json()["finished"])

    def test_reveal_and_missed_review(self):
        export_deck(self.root / "shared", sample_deck())
        with TestClient(quiz) as client:
            client.post("/api/import/deck123")
            session = client.post("/api/sessions", json={"deck_id": "deck123", "policy": "after_grading"}).json()["id"]
            self.assertEqual(client.post(f"/api/sessions/{session}/action", json={"action": "reveal"}).status_code, 409)
            client.post(f"/api/sessions/{session}/answer", json={"response": "wrong"})
            result = client.post(f"/api/sessions/{session}/action", json={"action": "next"}).json()
            self.assertEqual(result["missed"], 1)
            review = client.post("/api/sessions", json={"deck_id": "deck123", "missed_session_id": session})
            self.assertEqual(review.status_code, 200)
            self.assertNotIn("Secret answer", json.dumps(client.get(f"/api/sessions/{review.json()['id']}").json()))

    def test_incorrect_answer_retry_keeps_first_attempt_score(self):
        export_deck(self.root / "shared", sample_deck())
        with TestClient(quiz) as client:
            client.post("/api/import/deck123")
            session = client.post("/api/sessions", json={"deck_id": "deck123", "policy": "exam"}).json()["id"]
            path = f"/api/sessions/{session}"
            self.assertEqual(client.post(f"{path}/retry", json={"response": "secret answer"}).status_code, 409)
            first = client.post(f"{path}/answer", json={"response": "wrong", "card_id": "card123"}).json()
            self.assertFalse(first["feedback"]["correct"])
            self.assertEqual(client.post(f"{path}/retry", json={"response": "wrong again", "card_id": "other"}).status_code, 409)
            retry = client.post(f"{path}/retry", json={"response": "wrong again", "card_id": "card123"}).json()
            self.assertFalse(retry["retry_feedback"]["correct"])
            self.assertNotIn("Secret answer", json.dumps(retry))
            retry = client.post(f"{path}/retry", json={"response": "secret answer", "card_id": "card123"}).json()
            self.assertTrue(retry["retry_feedback"]["correct"])
            self.assertEqual(retry["feedback"]["response"], "wrong")
            self.assertEqual(retry["score"], 0)
            self.assertEqual(retry["missed"], 1)
            self.assertEqual(client.get(path).json()["retry_feedback"], retry["retry_feedback"])
            self.assertEqual(client.post(f"{path}/retry", json={"response": "secret answer"}).status_code, 409)
            self.assertTrue(client.post(f"{path}/action", json={"action": "next"}).json()["finished"])
            results = client.get(f"/api/quiz/sessions/{session}/results").json()
            self.assertEqual(results["score"], 0)
            self.assertEqual(results["results"][0]["response"], "wrong")
            review = client.post("/api/sessions", json={"deck_id": "deck123", "missed_session_id": session})
            self.assertEqual(review.status_code, 200)

    def test_retry_rejected_for_correct_or_skipped_answers(self):
        export_deck(self.root / "shared", sample_deck())
        with TestClient(quiz) as client:
            client.post("/api/import/deck123")
            correct = client.post("/api/sessions", json={"deck_id": "deck123"}).json()["id"]
            client.post(f"/api/sessions/{correct}/answer", json={"response": "secret answer"})
            self.assertEqual(client.post(f"/api/sessions/{correct}/retry", json={"response": "secret answer"}).status_code, 409)
            skipped = client.post("/api/sessions", json={"deck_id": "deck123"}).json()["id"]
            client.post(f"/api/sessions/{skipped}/action", json={"action": "skip"})
            self.assertEqual(client.post(f"/api/sessions/{skipped}/retry", json={"response": "secret answer"}).status_code, 409)

    def test_legacy_xlsx_import_into_quiz(self):
        workbook = Workbook()
        workbook.active.append(["Question", "Answer"])
        workbook.active.append(["What is two plus two?", "four"])
        data = io.BytesIO()
        workbook.save(data)
        with TestClient(quiz) as client:
            response = client.post("/api/legacy", files={"file": ("questions.xlsx", data.getvalue())})
            self.assertEqual(response.status_code, 200, response.text)
            session = client.post("/api/sessions", json={"deck_id": response.json()["id"]}).json()["id"]
            state = client.get(f"/api/sessions/{session}").json()
            self.assertEqual(state["question"], "What is two plus two?")
            self.assertNotIn("four", json.dumps(state))

    def test_quiz_contract_visibility_results_and_voice_command(self):
        export_deck(self.root / "shared", sample_deck())
        with TestClient(quiz) as client:
            client.post("/api/import/deck123")
            created = client.post("/api/quiz/sessions", json={"deck_id": "deck123", "answer_policy": "manual"}).json()
            session = created["session_id"]
            self.assertNotIn("Secret answer", json.dumps(created))
            self.assertEqual(client.post(f"/api/quiz/sessions/{session}/answer", json={"card_id": "wrong", "answer": "x"}).status_code, 409)
            result = client.post(f"/api/quiz/sessions/{session}/answer", json={"card_id": "card123", "answer": "wrong"})
            self.assertEqual(result.status_code, 200)
            self.assertNotIn("correct_answer", result.json())
            self.assertEqual(client.post(f"/api/quiz/sessions/{session}/answer", json={"card_id": "card123", "answer": "again"}).status_code, 409)
            self.assertEqual(client.post(f"/api/quiz/sessions/{session}/reveal").json()["answer"], "Secret answer")
            self.assertNotIn("answer", client.post(f"/api/quiz/sessions/{session}/hide-answer").json())
            self.assertEqual(client.get(f"/api/quiz/sessions/{session}/results").status_code, 409)
            self.assertTrue(client.post(f"/api/quiz/sessions/{session}/next").json()["finished"])
            results = client.get(f"/api/quiz/sessions/{session}/results").json()
            self.assertEqual(results["results"][0]["correct_answer"], "Secret answer")
            retry = client.post(f"/api/quiz/sessions/{session}/practice-missed")
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertNotIn("Secret answer", json.dumps(retry.json()))
            self.assertEqual(client.post("/api/tutor/voice-command", json={"text": "next question"}).json()["action"], "next")

    def test_after_grading_policy_and_skipped_results(self):
        export_deck(self.root / "shared", sample_deck())
        with TestClient(quiz) as client:
            client.post("/api/import/deck123")
            session = client.post("/api/quiz/sessions", json={"deck_id": "deck123", "answer_policy": "after_grading"}).json()["session_id"]
            self.assertEqual(client.post(f"/api/quiz/sessions/{session}/reveal").status_code, 409)
            response = client.post(f"/api/quiz/sessions/{session}/answer", json={"card_id": "card123", "answer": "wrong"}).json()
            self.assertEqual(response["correct_answer"], "Secret answer")
            self.assertNotIn("answer", client.post(f"/api/quiz/sessions/{session}/hide-answer").json())
            skipped = client.post("/api/quiz/sessions", json={"deck_id": "deck123"}).json()["session_id"]
            self.assertTrue(client.post(f"/api/quiz/sessions/{skipped}/skip").json()["finished"])
            self.assertEqual(client.get(f"/api/quiz/sessions/{skipped}/results").json()["skipped"], 1)

    def test_approved_manifest_import_and_invalid_status(self):
        root = self.root / "shared"
        folder = root / "approved123"
        folder.mkdir(parents=True)
        manifest = {"format_version": 1, "deck_id": "approved123", "title": "Approved",
                    "status": "approved", "card_count": 1, "created_at": "2026-01-01"}
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "cards.json").write_text(json.dumps({"cards": [{"id": "c1", "front": "Front?", "back": "Back"}]}), encoding="utf-8")
        with TestClient(quiz) as client:
            self.assertEqual(client.get("/api/available-decks").json()[0]["title"], "Approved")
            self.assertEqual(client.post("/api/import/approved123").status_code, 200)
            manifest["status"] = "draft"
            (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(client.post("/api/import/approved123").status_code, 422)
            self.assertIn("error", client.get("/api/available-decks").json()[0])


if __name__ == "__main__":
    unittest.main()
