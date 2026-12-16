import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf

from pdf2audio_app.services import (
    build_verbatim_qa,
    draft_script,
    extract_pdf_text,
    extract_page_titles,
    extract_question_titles,
    parse_dialogue,
)


class ParseDialogueTests(unittest.TestCase):
    def test_splits_turns_and_keeps_wrapped_lines_with_their_speaker(self):
        transcript = (
            "HOST_A: Welcome to the episode.\n"
            "This is the second sentence.\n"
            "HOST_B: Let's begin.\n"
            "SPEAKER 1: Here is the first point."
        )

        self.assertEqual(
            parse_dialogue(transcript),
            [
                ("speaker_a", "Welcome to the episode.\nThis is the second sentence."),
                ("speaker_b", "Let's begin."),
                ("speaker_a", "Here is the first point."),
            ],
        )

    def test_unlabeled_text_remains_synthesizable(self):
        self.assertEqual(
            parse_dialogue("A short podcast introduction."),
            [("speaker_a", "A short podcast introduction.")],
        )


class ExtractPdfTextTests(unittest.TestCase):
    def test_extracts_page_text_and_labels_the_source(self):
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "A useful source sentence.")
        content = document.tobytes()
        document.close()

        text = extract_pdf_text([("source.pdf", content)])

        self.assertIn("DOCUMENT: source.pdf", text)
        self.assertIn("[PAGE 1]", text)
        self.assertIn("A useful source sentence.", text)

    def test_rejects_non_pdf_uploads(self):
        with self.assertRaisesRegex(ValueError, "is not a PDF"):
            extract_pdf_text([("source.txt", b"not a PDF")])


class BuildVerbatimQaTests(unittest.TestCase):
    def test_preserves_question_answer_explanations_and_references(self):
        source = """DOCUMENT: study.pdf
[PAGE 1]
## 1. What is the major type of damage?
Answer: Corrosion.

Explanation: Moisture and oxygen can deteriorate the metal.

Why correct: Corrosion weakens the structure.

Reference: JSAT 2-13
"""

        result = build_verbatim_qa(source)

        self.assertIsNotNone(result)
        question_count, script = result
        self.assertEqual(question_count, 1)
        self.assertIn("HOST_A: 1. What is the major type of damage?", script)
        self.assertIn("HOST_B: Answer: Corrosion.", script)
        self.assertIn("HOST_A: Explanation: Moisture and oxygen can deteriorate the metal.", script)
        self.assertIn("HOST_B: Why correct: Corrosion weakens the structure.", script)
        self.assertIn("HOST_A: Reference: JSAT 2-13", script)
        self.assertNotIn("DOCUMENT:", script)
        self.assertNotIn("[PAGE 1]", script)

    def test_returns_none_for_numbered_content_without_answers(self):
        self.assertIsNone(build_verbatim_qa("1. A numbered heading without an answer."))

    def test_extracts_printed_page_title_for_intro_context(self):
        source = """DOCUMENT: chapter.pdf
[PAGE 1]
Sheet Metal
Oral Questions
## 1. What are methods for forming sheet metal?
Answer: Bending, stretching, and shrinking.
"""

        self.assertEqual(extract_page_titles(source), ["Sheet Metal", "Oral Questions"])

    @patch("pdf2audio_app.services.make_client")
    def test_draft_appends_source_qa_without_sending_it_to_the_model(self, make_client):
        source = """## 1. What is the major type of damage?
Answer: Corrosion.
Explanation: Moisture and oxygen can deteriorate the metal.
Why correct: Corrosion weakens the structure.
Reference: JSAT 2-13
"""
        model_text = "HOST_A: Welcome to the review.\nHOST_B: Thanks for joining."
        make_client.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=model_text),
                )
            ]
        )

        script = draft_script(
            source=source,
            provider="ollama",
            model="test-model",
            template="Podcast",
            subject="Sheet Metal",
            instructions="",
            intro_instructions="",
            dialog_instructions="",
        )

        prompt = make_client.return_value.chat.completions.create.call_args.kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("Use this subject exactly: Sheet Metal.", prompt)
        self.assertNotIn("Answer: Corrosion.", prompt)
        self.assertIn("HOST_A: Welcome to our podcast about Sheet Metal in aviation.", script)
        self.assertIn(model_text, script)
        self.assertIn("HOST_A: 1. What is the major type of damage?", script)
        self.assertIn("HOST_B: Answer: Corrosion.", script)
        self.assertIn("HOST_A: Explanation: Moisture and oxygen can deteriorate the metal.", script)
        self.assertIn("HOST_B: Why correct: Corrosion weakens the structure.", script)
        self.assertIn("HOST_A: Reference: JSAT 2-13", script)

    @patch("pdf2audio_app.services.make_client")
    def test_auto_subject_prompt_uses_page_heading_and_question_titles(self, make_client):
        source = """DOCUMENT: chapter.pdf
[PAGE 1]
Sheet Metal
## 1. What are methods for forming sheet metal?
Answer: Bending, stretching, and shrinking.
"""
        make_client.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="HOST_A: Welcome to the episode.\n"
                        "HOST_B: Let's begin."
                    ),
                )
            ]
        )

        script = draft_script(
            source=source,
            provider="ollama",
            model="test-model",
            template="Podcast",
            subject="",
            instructions="",
            intro_instructions="",
            dialog_instructions="",
        )

        prompt = make_client.return_value.chat.completions.create.call_args.kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("Use this subject exactly: Sheet Metal.", prompt)
        self.assertIn("1. What are methods for forming sheet metal?", prompt)
        self.assertNotIn("Answer: Bending", prompt)
        self.assertTrue(
            script.startswith("HOST_A: Welcome to our podcast about Sheet Metal in aviation.")
        )


if __name__ == "__main__":
    unittest.main()
