import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf

from pdf2audio_app.services import (
    CHAPTER_QA_TEMPLATE,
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


class ChapterQaPresetTests(unittest.TestCase):
    source = """DOCUMENT: chapter.pdf
[PAGE 1]
CHAPTER 7 - WIDGETS
## 1. What does a widget do?
Answer: It regulates flow.

Explanation: A valve restricts movement.

Why correct: Restriction controls the rate.

Page Reference: AB 7-3
"""

    def test_formats_source_questions_without_embedded_example_content(self):
        result = build_verbatim_qa(
            self.source,
            style="chapter_qa",
            chapter_title="CHAPTER 7 - WIDGETS",
            podcast_title="WIDGET PODCAST",
        )

        self.assertIsNotNone(result)
        question_count, script = result
        self.assertEqual(question_count, 1)
        self.assertIn("# CHAPTER 7 - WIDGETS", script)
        self.assertIn("## WIDGET PODCAST", script)
        self.assertIn("### Two-Speaker Study Format", script)
        self.assertIn("### QUESTION 1 - WHAT DOES A WIDGET DO", script)
        self.assertIn("HOST_A: Let's start with Question 1. What does a widget do?", script)
        self.assertIn("HOST_B: It regulates flow.", script)
        self.assertIn("HOST_A: Let's explain that. A valve restricts movement.", script)
        self.assertIn("HOST_B: Why correct? Restriction controls the rate.", script)
        self.assertIn("HOST_A: Page Reference: AB 7-3", script)
        self.assertNotIn("kilo", script.casefold())

    @patch("pdf2audio_app.services.make_client")
    def test_draft_places_intro_before_questions_and_closing_after(self, make_client):
        model_text = (
            "HOST_A: Welcome to the widget review.\n"
            "HOST_B: Thanks for joining us."
        )
        make_client.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=model_text))]
        )

        script = draft_script(
            source=self.source,
            provider="ollama",
            model="test-model",
            template=CHAPTER_QA_TEMPLATE,
            subject="CHAPTER 7 - WIDGETS",
            podcast_title="WIDGET PODCAST",
            instructions="",
            intro_instructions="",
            dialog_instructions="",
        )

        prompt = make_client.return_value.chat.completions.create.call_args.kwargs[
            "messages"
        ][1]["content"]
        self.assertNotIn("It regulates flow.", prompt)
        self.assertLess(
            script.index("# CHAPTER 7 - WIDGETS"),
            script.index("HOST_A: Welcome to the widget review."),
        )
        self.assertLess(
            script.index("HOST_B: It regulates flow."),
            script.index("HOST_B: Thanks for joining us."),
        )

    def test_chapter_heading_wins_over_page_number_artifact(self):
        source = """DOCUMENT: guide.pdf
[PAGE 1]
8-8
Airframe Study Guide
CHAPTER 1 -AIRCRAFT STRUCTURAL ASSEMBLY AND RIGGING
ORAL QUESTIONS
## 1. What does the valve do?
Answer - It limits the flow. (Page Reference: AB 1-3)
"""

        self.assertEqual(
            extract_page_titles(source)[0],
            "CHAPTER 1 - AIRCRAFT STRUCTURAL ASSEMBLY AND RIGGING",
        )

    def test_answer_dash_and_inline_page_reference_are_parsed(self):
        source = """DOCUMENT: guide.pdf
[PAGE 1]
CHAPTER 1 - SAMPLE
## 1. What does the valve do?
Answer - It limits the flow. (Page Reference: AB 1-3)
## 2. Name the two settings.
Answer- Open and closed. (Reference: AB 1-4)
## 1. Project: Build a display model. (Level 1)
"""

        result = build_verbatim_qa(
            source,
            style="chapter_qa",
            chapter_title="CHAPTER 1 - SAMPLE",
        )

        self.assertIsNotNone(result)
        question_count, script = result
        self.assertEqual(question_count, 2)
        self.assertNotIn("Project: Build a display model", script)
        self.assertIn("HOST_B: It limits the flow.", script)
        self.assertIn("HOST_A: Page Reference: AB 1-3", script)
        self.assertIn("HOST_B: Open and closed.", script)
        self.assertIn("HOST_A: Page Reference: AB 1-4", script)

    def test_headings_are_not_spoken(self):
        transcript = (
            "# CHAPTER 7 - WIDGETS\n"
            "## WIDGET PODCAST\n"
            "### QUESTION 1 - WHAT DOES A WIDGET DO?\n"
            "HOST_A: What does a widget do?\n"
            "HOST_B: It regulates flow."
        )

        self.assertEqual(
            parse_dialogue(transcript),
            [
                ("speaker_a", "What does a widget do?"),
                ("speaker_b", "It regulates flow."),
            ],
        )


if __name__ == "__main__":
    unittest.main()
