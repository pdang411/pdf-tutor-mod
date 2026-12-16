import io
import os
import sqlite3
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import pymupdf as fitz
import requests
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import Workbook

from pdf_tutor_app.config import get_settings
from pdf_tutor_app.db import initialize_database, connect
from pdf_tutor_app.main import app
from pdf_tutor_app.services.grading import check_answer
from pdf_tutor_app.services import ollama_client, openrouter_client, piper_client
from pdf_tutor_app.services.flashcard_service import is_duplicate_front
from pdf_tutor_app.services.pdf_service import extract_ocr_page, inspect_pdf
from pdf_tutor_app.services.qa_parser import (
    _parse_qa_lines,
    extract_questions_from_excel,
    extract_questions_from_pdf,
)


class ParsingTests(unittest.TestCase):
    def test_pdf_page_count_outline_and_text(self):
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "A cached page of study text.")
        pdf.set_toc([[1, "Introduction", 1]])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            pdf.save(path)
            pdf.close()
            page_count, outline, pages = inspect_pdf(path)
        self.assertEqual(page_count, 1)
        self.assertEqual(outline[0]["page"], 1)
        self.assertEqual(pages[0][0], 1)
        self.assertIn("cached page", pages[0][1])

    def test_rejects_empty_and_corrupt_pdfs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.pdf"
            path.write_bytes(b"not a pdf")
            with self.assertRaises(Exception):
                inspect_pdf(path)
            path.write_bytes(b"%PDF-")
            with self.assertRaises(Exception):
                inspect_pdf(path)

    def test_labeled_and_tab_separated_pairs(self):
        self.assertEqual(
            _parse_qa_lines(["Question 1: What is 2+2?", "Answer 1: Four."]),
            [("What is 2+2?", "Four.")],
        )
        self.assertEqual(
            _parse_qa_lines(["Term\tDefinition"]),
            [("Term", "Definition")],
        )

    def test_pdf_qa_extraction(self):
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text(
            (72, 72),
            "Question 1: What is photosynthesis?\nAnswer 1: Plants convert light to energy.",
        )
        content = pdf.tobytes()
        pdf.close()
        self.assertEqual(
            extract_questions_from_pdf(content),
            [("What is photosynthesis?", "Plants convert light to energy.")],
        )

    def test_excel_skips_header_and_empty_rows(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Question", "Answer"])
        sheet.append(["What is 2+2?", "4"])
        sheet.append([None, "ignored"])
        output = io.BytesIO()
        workbook.save(output)
        self.assertEqual(
            extract_questions_from_excel(output.getvalue()), [("What is 2+2?", "4")]
        )


class GradingTests(unittest.TestCase):
    def test_exact_case_punctuation_substring_and_similarity(self):
        self.assertTrue(check_answer("A RED fox!", "a red fox"))
        self.assertTrue(check_answer("the mitochondria", "mitochondria"))
        self.assertTrue(check_answer("photosynthesi", "photosynthesis"))
        self.assertFalse(check_answer("completely unrelated", "photosynthesis"))
        self.assertTrue(is_duplicate_front("What is photosynthesis?", ["What is photosynthesis"]))
        self.assertTrue(is_duplicate_front("What is photosynthesi?", ["What is photosynthesis?"]))


class VoiceCommandTests(unittest.TestCase):
    def test_next_and_skip_commands_are_recognized(self):
        from pdf_tutor_app.services.voice_commands import is_next_command

        for command in ("next question", "skip", "continue", "next one!"):
            self.assertTrue(is_next_command(command))
        self.assertFalse(is_next_command("the answer is photosynthesis"))


class IntegrationClientTests(unittest.TestCase):
    def setUp(self):
        get_settings.cache_clear()

    def tearDown(self):
        piper_client._synthesize_cached.cache_clear()
        get_settings.cache_clear()

    def test_ollama_uses_configured_model_and_bounded_output(self):
        response = Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "Answer"}}]}
        with patch.dict(
            os.environ,
            {
                "OLLAMA_BASE_URL": "http://ollama.test:11434/v1",
                "OLLAMA_MODEL": "qwen3-coder:latest",
            },
        ):
            get_settings.cache_clear()
            with patch.object(ollama_client._session, "post", return_value=response) as post:
                self.assertEqual(
                    ollama_client.chat([{"role": "user", "content": "Hi"}]), "Answer"
                )
            args, kwargs = post.call_args
            self.assertEqual(args[0], "http://ollama.test:11434/v1/chat/completions")
            self.assertEqual(kwargs["json"]["model"], "qwen3-coder:latest")
            self.assertEqual(kwargs["json"]["max_tokens"], 2048)
            self.assertFalse(kwargs["json"]["stream"])

    def test_ollama_health_checks_exact_installed_tag(self):
        response = Mock(status_code=200)
        response.json.return_value = {"models": [{"name": "qwen3-coder:latest"}]}
        with patch.dict(
            os.environ,
            {
                "OLLAMA_BASE_URL": "http://ollama.test:11434/v1",
                "OLLAMA_MODEL": "qwen3-coder:latest",
            },
        ):
            get_settings.cache_clear()
            with patch.object(ollama_client._session, "get", return_value=response) as get:
                status = ollama_client.check_ollama()
        self.assertEqual(
            get.call_args.args[0], "http://ollama.test:11434/api/tags"
        )
        self.assertEqual(status["status"], "ok")
        self.assertTrue(status["model_configured"])

    def test_ollama_timeout_is_explicit(self):
        with patch.object(ollama_client._session, "post", side_effect=requests.Timeout):
            with self.assertRaises(HTTPException) as raised:
                ollama_client.chat([{"role": "user", "content": "Hi"}])
        self.assertEqual(raised.exception.status_code, 504)

    def test_openrouter_health_models_and_price_order(self):
        response = Mock(status_code=200)
        response.json.side_effect = [
            {"data": {"label": "test"}},
            {"data": [
                {"id": "paid/model", "pricing": {"prompt": "0.000002", "completion": "0.000004"}},
                {"id": "free/model", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "image/model", "architecture": {"output_modalities": ["image"]}},
                {"id": "unknown/model", "pricing": {}},
            ]},
        ]
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            get_settings.cache_clear()
            with patch.object(openrouter_client._session, "request", return_value=response) as request:
                self.assertEqual(openrouter_client.check_openrouter()["status"], "ok")
                models = openrouter_client.list_models()
        self.assertEqual([model["id"] for model in models], ["free/model", "paid/model", "unknown/model"])
        self.assertEqual(models[1]["prompt_per_million"], "2.000000")
        self.assertEqual(request.call_args_list[0].args, ("GET", "https://openrouter.ai/api/v1/key"))
        self.assertEqual(request.call_args_list[0].kwargs["headers"]["Authorization"], "Bearer test-key")

    def test_openrouter_missing_key_and_rejected_key_are_explicit(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            get_settings.cache_clear()
            self.assertEqual(openrouter_client.check_openrouter()["status"], "not configured")
            with self.assertRaises(HTTPException) as raised:
                openrouter_client.list_models()
            self.assertEqual(raised.exception.status_code, 503)
        response = Mock(status_code=401)
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            get_settings.cache_clear()
            with patch.object(openrouter_client._session, "request", return_value=response):
                result = openrouter_client.check_openrouter()
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("test-key", str(result))

    def test_piper_posts_wav_with_selected_voice(self):
        output = io.BytesIO()
        with wave.open(output, "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(22050)
            target.writeframes(b"\0\0")
        response = Mock(content=output.getvalue())
        response.raise_for_status.return_value = None
        with patch.dict(os.environ, {"TTS_BASE_URL": "http://piper.test:5000"}):
            get_settings.cache_clear()
            with patch.object(piper_client._session, "post", return_value=response) as post:
                result = piper_client.synthesize("read this", voice="en_US-test")
        self.assertTrue(result.startswith(b"RIFF"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["response_format"], "wav")
        self.assertEqual(payload["voice"], "en_US-test")

    def test_ocr_is_off_by_default(self):
        with patch.dict(os.environ, {"OCR_ENABLED": "false"}):
            get_settings.cache_clear()
            with self.assertRaises(HTTPException) as raised:
                extract_ocr_page(Path("missing.pdf"), 1)
        self.assertEqual(raised.exception.status_code, 409)


class DatabaseTests(unittest.TestCase):
    def test_decks_cards_and_review_events_persist(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tutor.sqlite3"
            initialize_database(path)
            db = connect(path)
            try:
                db.execute(
                    """INSERT INTO decks(id, title, source_scope, created_at, updated_at)
                       VALUES ('deck', 'Study', 'manual', 'now', 'now')"""
                )
                db.execute(
                    """INSERT INTO cards(id, deck_id, front, back, created_at, updated_at)
                       VALUES ('card', 'deck', 'Q', 'A', 'now', 'now')"""
                )
                db.execute(
                    """INSERT INTO review_events
                       (id, card_id, card_front, card_back, rating, reviewed_at)
                       VALUES ('review', 'card', 'Q', 'A', 'known', 'now')"""
                )
                db.commit()
            finally:
                db.close()
            db = connect(path)
            try:
                rating = db.execute(
                    "SELECT rating FROM review_events WHERE card_id = 'card'"
                ).fetchone()["rating"]
                self.assertEqual(rating, "known")
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        """INSERT INTO review_events
                           (id, card_id, card_front, card_back, rating, reviewed_at)
                           VALUES ('bad', 'missing', 'Q', 'A', 'known', 'now')"""
                    )
            finally:
                db.close()
            db = connect(path)
            try:
                db.execute("DELETE FROM cards WHERE id = 'card'")
                db.commit()
                event = db.execute(
                    "SELECT card_id, card_front, rating FROM review_events WHERE id = 'review'"
                ).fetchone()
                self.assertIsNone(event["card_id"])
                self.assertEqual(event["card_front"], "Q")
                self.assertEqual(event["rating"], "known")
            finally:
                db.close()


class ApiTests(unittest.TestCase):
    def test_pdf_upload_deduplication_page_text_and_range_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "data"
            environment = {
                "APP_DATA_DIR": str(data_dir),
                "DATABASE_PATH": str(data_dir / "tutor.sqlite3"),
            }
            pdf = fitz.open()
            page = pdf.new_page()
            page.insert_text((72, 72), "A page served from the local library.")
            content = pdf.tobytes()
            pdf.close()
            with patch.dict(os.environ, environment):
                get_settings.cache_clear()
                try:
                    with TestClient(app) as client:
                        uploaded = client.post(
                            "/api/documents",
                            files={"file": ("sample.pdf", content, "application/pdf")},
                        )
                        self.assertEqual(uploaded.status_code, 200, uploaded.text)
                        document_id = uploaded.json()["id"]
                        page_response = client.get(
                            f"/api/documents/{document_id}/pages/1"
                        )
                        self.assertIn("local library", page_response.json()["extracted_text"])
                        ranged = client.get(
                            f"/api/documents/{document_id}/file",
                            headers={"Range": "bytes=0-9"},
                        )
                        self.assertEqual(ranged.status_code, 206)
                        self.assertEqual(len(ranged.content), 10)
                        duplicate = client.post(
                            "/api/documents",
                            files={"file": ("renamed.pdf", content, "application/pdf")},
                        )
                        self.assertEqual(duplicate.json()["id"], document_id)
                        deck = client.post(
                            "/api/decks",
                            json={
                                "title": "Sample deck",
                                "document_id": document_id,
                                "source_scope": "manual",
                            },
                        )
                        self.assertEqual(deck.status_code, 200, deck.text)
                        deck_id = deck.json()["id"]
                        card = client.post(
                            f"/api/decks/{deck_id}/cards",
                            json={"front": "Question", "back": "Answer"},
                        )
                        card_id = card.json()["id"]
                        updated = client.patch(
                            f"/api/cards/{card_id}",
                            json={"front": "Updated question"},
                        )
                        self.assertEqual(updated.status_code, 200, updated.text)
                        review = client.post(
                            f"/api/cards/{card_id}/review",
                            json={"rating": "known", "response_text": "Answer"},
                        )
                        self.assertEqual(review.status_code, 200, review.text)
                        reopened = client.get(f"/api/decks/{deck_id}").json()
                        self.assertEqual(reopened["cards"][0]["last_rating"], "known")
                        self.assertEqual(
                            client.delete(f"/api/cards/{card_id}").status_code, 200
                        )
                        self.assertEqual(
                            client.delete(f"/api/documents/{document_id}").status_code,
                            409,
                        )
                        self.assertEqual(
                            client.delete(f"/api/decks/{deck_id}").status_code, 200
                        )
                        self.assertEqual(
                            client.delete(f"/api/documents/{document_id}").status_code,
                            200,
                        )
                finally:
                    get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
