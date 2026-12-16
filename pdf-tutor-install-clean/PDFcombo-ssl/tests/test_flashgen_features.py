import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from pdf_tutor_app.config import get_settings
from pdf_tutor_app.main import app
from pdf_tutor_app.services import flashcard_service, ollama_client


class FlashGenFeatureTests(unittest.TestCase):
    def setUp(self):
        get_settings.cache_clear()

    def tearDown(self):
        get_settings.cache_clear()

    def test_selected_ollama_model_and_timeout_are_used(self):
        response = Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "Answer"}}]}
        with patch.object(ollama_client._session, "post", return_value=response) as post:
            result = ollama_client.chat(
                [{"role": "user", "content": "Hi"}],
                model="qwen3.8",
                timeout=7,
            )
        self.assertEqual(result, "Answer")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "qwen3.8")
        self.assertEqual(post.call_args.kwargs["timeout"], 7)

    def test_model_picker_includes_default_and_installed_tags(self):
        with patch.dict(os.environ, {"OLLAMA_MODEL": "qwen3-coder:latest"}, clear=False):
            get_settings.cache_clear()
            choices = ollama_client.ollama_model_choices(
                ["qwen3-coder:latest", "other:latest"]
            )
        self.assertEqual(choices[0], "qwen3-coder:latest")
        self.assertIn("qwen3.6", choices)
        self.assertIn("qwen3.8", choices)
        self.assertIn("other:latest", choices)
        self.assertEqual(len(choices), len(set(choices)))

    def test_generation_timeout_is_configurable(self):
        with patch.dict(os.environ, {"FLASHCARD_TIMEOUT_SECONDS": "45"}):
            get_settings.cache_clear()
            self.assertEqual(flashcard_service.generation_timeout_seconds(), 45)

    def test_ollama_uses_64000_token_budget(self):
        topics = [
            "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf",
            "hotel", "india", "juliet", "kilo", "lima", "mike", "november",
            "oscar", "papa", "quebec", "romeo", "sierra", "tango", "uniform",
            "victor",
        ]
        source = "Study text. " + " ".join(f"Answer {topic}." for topic in topics)
        cards = [
            {"front": f"What is the value of {topic}?",
             "back": f"Answer {topic}.",
             "source_page_start": 1, "source_page_end": 1,
             "source_excerpt": f"Answer {topic}."}
            for topic in topics
        ]
        with patch.object(
            flashcard_service, "chat",
            return_value=json.dumps({"cards": cards}),
        ) as chat:
            result = flashcard_service.generate_cards([(1, source)], count=22)
        self.assertEqual(len(result), 22)
        self.assertEqual(chat.call_args.kwargs["max_tokens"], 64000)

    def test_ollama_fills_missing_cards_in_second_request(self):
        topics = [
            "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf",
            "hotel", "india", "juliet", "kilo", "lima", "mike", "november",
            "oscar", "papa", "quebec", "romeo", "sierra", "tango", "uniform",
            "victor",
        ]
        source = "Study text. " + " ".join(f"Answer {topic}." for topic in topics)
        def payload(start, end):
            return json.dumps({"cards": [
                {"front": f"What is the value of {topic}?",
                 "back": f"Answer {topic}.",
                 "source_page_start": 1, "source_page_end": 1,
                 "source_excerpt": f"Answer {topic}."}
                for topic in topics[start:end]
            ]})
        with patch.object(
            flashcard_service, "chat",
            side_effect=[payload(0, 15), payload(15, 22)],
        ) as chat:
            result = flashcard_service.generate_cards([(1, source)], count=22)
        self.assertEqual(len(result), 22)
        self.assertEqual(chat.call_count, 2)
        self.assertIn("what is the value of alpha", chat.call_args_list[1].args[0][1]["content"])

    def test_card_count_limit_is_50(self):
        answers = [f"Answer {index}." for index in range(33)]
        source = "Study text. " + " ".join(answers)
        cards = [
            {"front": f"Question {index}", "back": answer,
             "source_page_start": 1, "source_page_end": 1, "source_excerpt": answer}
            for index, answer in enumerate(answers)
        ]
        with patch.object(flashcard_service, "_generate_chunk", return_value=cards):
            with patch.object(flashcard_service, "is_duplicate_front", return_value=False):
                result = flashcard_service.generate_cards([(1, source)], count=33)
        self.assertEqual(len(result), 33)

    def test_card_count_above_50_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            flashcard_service.generate_cards([(1, "Study text")], count=51)
        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("1 and 50", raised.exception.detail)

    def test_openrouter_uses_64000_token_budget(self):
        topics = ["alpha", "bravo", "charlie", "delta", "echo"]
        source = "Study text. " + " ".join(f"Answer {topic}." for topic in topics)
        cards = [
            {"front": f"What is {topic}?", "back": f"Answer {topic}.",
             "source_page_start": 1, "source_page_end": 1,
             "source_excerpt": f"Answer {topic}."}
            for topic in topics
        ]
        with patch.object(
            flashcard_service, "openrouter_chat",
            return_value=json.dumps({"cards": cards}),
        ) as chat:
            result = flashcard_service.generate_cards(
                [(1, source)], count=5, provider="openrouter", model="example/model"
            )
        self.assertEqual(len(result), 5)
        self.assertEqual(chat.call_args.kwargs["max_tokens"], 64000)
        self.assertEqual(chat.call_args.args[1], "example/model")

    def test_openrouter_fills_missing_cards_in_second_request(self):
        topics = ["alpha", "bravo", "charlie", "delta", "echo"]
        source = "Study text. " + " ".join(f"Answer {topic}." for topic in topics)
        def payload(start, end):
            return json.dumps({"cards": [
                {"front": f"What is {topic}?", "back": f"Answer {topic}.",
                 "source_page_start": 1, "source_page_end": 1,
                 "source_excerpt": f"Answer {topic}."}
                for topic in topics[start:end]
            ]})
        with patch.object(
            flashcard_service, "openrouter_chat",
            side_effect=[payload(0, 2), payload(2, 5)],
        ) as chat:
            result = flashcard_service.generate_cards(
                [(1, source)], count=5, provider="openrouter", model="example/model"
            )
        self.assertEqual(len(result), 5)
        self.assertEqual(chat.call_count, 2)
        retry_prompt = chat.call_args_list[1].args[0][1]["content"]
        self.assertIn("Create 3 concise standard flashcards", retry_prompt)
        self.assertIn("what is alpha", retry_prompt)

    def test_generation_uses_at_most_50_source_pages(self):
        pages = [(number, f"Unique fact {number}.") for number in range(1, 61)]
        with patch.object(
            flashcard_service, "_generate_chunk", return_value=[]
        ) as generate:
            flashcard_service.generate_cards(
                pages, count=5, provider="openrouter", model="example/model"
            )
        context = generate.call_args_list[0].args[0]
        self.assertIn("Unique fact 50.", context)
        self.assertNotIn("Unique fact 51.", context)

    def test_cards_with_text_not_in_source_are_dropped(self):
        source = "Stress corrosion cracking affects aluminum structures."
        grounded = {
            "front": "What affects aluminum structures?",
            "back": "Stress corrosion cracking affects aluminum structures.",
            "source_page_start": 1, "source_page_end": 1,
            "source_excerpt": "Stress corrosion cracking affects aluminum structures.",
        }
        invented = {
            "front": "What causes rainbow rust?",
            "back": "Unicorn dust causes rainbow rust.",
            "source_page_start": 1, "source_page_end": 1,
            "source_excerpt": "Unicorn dust causes rainbow rust.",
        }
        with patch.object(
            flashcard_service, "_generate_chunk", return_value=[grounded, invented]
        ):
            result = flashcard_service.generate_cards([(1, source)], count=2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["back"], grounded["back"])

    def test_question_with_words_outside_source_is_dropped(self):
        source = "Stress corrosion cracking affects aluminum structures."
        card = {
            "front": "What causes rainbow rust in aluminum structures?",
            "back": "Stress corrosion cracking affects aluminum structures.",
            "source_page_start": 1, "source_page_end": 1,
            "source_excerpt": "Stress corrosion cracking affects aluminum structures.",
        }
        with patch.object(flashcard_service, "_generate_chunk", return_value=[card]):
            result = flashcard_service.generate_cards([(1, source)], count=1)
        self.assertEqual(result, [])

    def test_generation_stops_before_calling_ollama_when_deadline_passes(self):
        with patch.object(flashcard_service.time, "monotonic", side_effect=[0, 10]):
            with patch.object(flashcard_service, "chat") as chat:
                with self.assertRaises(HTTPException) as raised:
                    flashcard_service.generate_cards(
                        [(1, "Study text")], count=1, timeout=1
                    )
        self.assertEqual(raised.exception.status_code, 504)
        chat.assert_not_called()

    def test_clear_cards_keeps_deck(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "data"
            with patch.dict(os.environ, {
                "APP_DATA_DIR": str(data_dir),
                "DATABASE_PATH": str(data_dir / "flash_gen.sqlite3"),
            }):
                get_settings.cache_clear()
                try:
                    with TestClient(app) as client:
                        deck = client.post(
                            "/api/decks", json={"title": "Old cards"}
                        ).json()
                        for index in range(2):
                            response = client.post(
                                f"/api/decks/{deck['id']}/cards",
                                json={"front": f"Q{index}", "back": "A"},
                            )
                            self.assertEqual(response.status_code, 200)
                        cleared = client.delete(f"/api/decks/{deck['id']}/cards")
                        self.assertEqual(cleared.status_code, 200)
                        self.assertEqual(cleared.json()["deleted_cards"], 2)
                        self.assertEqual(
                            client.get(f"/api/decks/{deck['id']}").json()["cards"], []
                        )
                finally:
                    get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
