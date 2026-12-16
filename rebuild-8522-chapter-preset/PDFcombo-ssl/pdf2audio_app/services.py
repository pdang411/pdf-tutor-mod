from __future__ import annotations

import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Literal

import pymupdf
import requests
from openai import OpenAI

from . import config

Provider = Literal["ollama", "openrouter"]

# Reusable format presets. Question/answer content always comes from the uploaded
# PDF; these constants only describe how that content is presented.
CHAPTER_QA_TEMPLATE = "Chapter Q&A Study"
DEFAULT_PODCAST_TITLE = "STUDY PODCAST"
DEFAULT_FORMAT_LABEL = "Two-Speaker Study Format"

_SPEAKER_PREFIX = re.compile(
    r"^\s*\*{0,2}\s*(HOST[_ ]?[AB]|SPEAKER[- _]?[12])\s*\*{0,2}\s*:\s*(.*)$",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(r"^\s*(?:#{1,6}\s*)?(\d+)[.)]\s*(.+?)\s*$")
_QA_FIELD = re.compile(
    r"^\s*\(?\s*(Answer|Explanation|Why correct\??|Page Reference|Reference|Formula)\s*[-:]?\s*(.*?)\s*$",
    re.IGNORECASE,
)
_INLINE_REFERENCE = re.compile(
    r"\s*\((?:Page\s+)?Reference\s*:\s*([^)]+)\)",
    re.IGNORECASE,
)
_MARKDOWN_HEADING = re.compile(r"^\s*#{1,6}\s+\S")
_MARKDOWN_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_CHAPTER_TITLE = re.compile(r"^CHAPTER\s+[\w-]+\s*-\s*.+$", re.IGNORECASE)
_PAGE_NUMBER = re.compile(r"^\d+[-.]\d+$|^\d+$")
_SECTION_MARKERS = {"oral questions", "practical test"}


def _extract_inline_reference(text: str) -> tuple[str, str]:
    """Split a trailing ``(Page Reference: X)`` out of a source field."""
    match = _INLINE_REFERENCE.search(text)
    if not match:
        return text, ""
    cleaned = (text[: match.start()] + text[match.end() :]).strip()
    return cleaned, match.group(1).strip()


def _reference_item(text: str, chapter_style: bool) -> tuple[str, str]:
    label = "Page Reference" if chapter_style else "Reference"
    return "speaker_a", f"{label}: {text}"


_SPEAKER_NAMES = {
    "HOSTA": "speaker_a",
    "HOSTB": "speaker_b",
    "SPEAKER1": "speaker_a",
    "SPEAKER2": "speaker_b",
}
_FIELD_SPEAKERS = {
    "answer": "speaker_b",
    "explanation": "speaker_a",
    "why correct": "speaker_b",
    "reference": "speaker_a",
    "page reference": "speaker_a",
    "formula": "speaker_b",
}
_FIELD_LABELS = {
    "answer": "Answer",
    "explanation": "Explanation",
    "why correct": "Why correct",
    "reference": "Reference",
    "page reference": "Reference",
    "formula": "Formula",
}


def is_chapter_qa_template(template: str) -> bool:
    """Return True when the selected format requests the chapter study preset."""
    return template.strip().casefold() == CHAPTER_QA_TEMPLATE.casefold()


def _normalize_field(field: str) -> str:
    return re.sub(r"[^a-z ]", "", field.strip().casefold())


def _chapter_field(field: str, text: str) -> tuple[str, str]:
    """Render one source field with the chapter study preset's spoken scaffold."""
    field = _normalize_field(field)
    if field == "answer":
        return "speaker_b", text
    if field == "explanation":
        return "speaker_a", f"Let's explain that. {text}".strip()
    if field == "why correct":
        return "speaker_b", f"Why correct? {text}".strip()
    if field in ("reference", "page reference"):
        return "speaker_a", f"Page Reference: {text}".strip()
    if field == "formula":
        return "speaker_b", f"Formula: {text}".strip()
    return "speaker_a", text


def _chapter_header(chapter_title: str, podcast_title: str) -> str:
    heading = chapter_title.strip()
    podcast = podcast_title.strip() or DEFAULT_PODCAST_TITLE
    lines = [f"# {heading}"] if heading else []
    lines.extend(
        [
            f"## {podcast}",
            f"### {DEFAULT_FORMAT_LABEL}",
        ]
    )
    return "\n".join(lines)


def make_client(provider: Provider) -> OpenAI:
    if provider == "openrouter":
        if not config.OPENROUTER_API_KEY:
            raise ValueError(
                "OpenRouter is not configured. Set OPENROUTER_API_KEY in the "
                "Compose environment."
            )
        return OpenAI(
            base_url=config.OPENROUTER_BASE_URL,
            api_key=config.OPENROUTER_API_KEY,
            timeout=config.LLM_TIMEOUT_SECONDS,
            max_retries=0,
            default_headers={
                "HTTP-Referer": "http://localhost:8522",
                "X-Title": "PDF2Audio Podcast Maker",
            },
        )

    return OpenAI(
        base_url=config.OLLAMA_BASE_URL,
        api_key="ollama",
        timeout=config.LLM_TIMEOUT_SECONDS,
        max_retries=0,
    )


def list_models(provider: Provider) -> list[str]:
    client = make_client(provider)
    try:
        models = client.models.list().data
        return sorted(
            {str(model.id) for model in models if getattr(model, "id", None)},
            key=str.lower,
        )
    finally:
        client.close()


def extract_pdf_text(files: list[tuple[str, bytes]]) -> str:
    documents: list[str] = []
    for filename, content in files:
        if not filename.lower().endswith(".pdf"):
            raise ValueError(f"{filename or 'Uploaded file'} is not a PDF.")
        if not content:
            raise ValueError(f"{filename or 'Uploaded PDF'} is empty.")
        try:
            with pymupdf.open(stream=content, filetype="pdf") as document:
                pages = [
                    f"[PAGE {index}]\n{text}"
                    for index, page in enumerate(document, start=1)
                    if (text := page.get_text("text").strip())
                ]
        except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
            raise ValueError(f"{filename or 'Uploaded file'} is not a readable PDF.") from exc

        if not pages:
            raise ValueError(
                f"{filename or 'Uploaded PDF'} has no extractable text. "
                "Scanned PDFs need OCR before they can be used."
            )
        documents.append(f"DOCUMENT: {filename}\n\n" + "\n\n".join(pages))

    if not documents:
        raise ValueError("Upload at least one PDF.")
    return "\n\n---\n\n".join(documents)


def build_verbatim_qa(
    source: str,
    *,
    style: str = "default",
    chapter_title: str = "",
    podcast_title: str = "",
    include_header: bool = True,
) -> tuple[int, str] | None:
    """Render numbered source Q&A as speaker-labeled dialogue.

    ``style="chapter_qa"`` applies the reusable chapter study preset: a chapter
    heading, a question title for each item, and fixed two-speaker scaffolding.
    Every factual detail still comes verbatim from ``source``.
    """
    lines = source.splitlines()
    starts = [
        index
        for index, line in enumerate(lines)
        if _QUESTION_START.match(line)
    ]
    if not starts:
        return None

    blocks = [
        lines[start : starts[index + 1] if index + 1 < len(starts) else len(lines)]
        for index, start in enumerate(starts)
    ]

    def contains_answer(block: list[str]) -> bool:
        for line in block:
            field_match = _QA_FIELD.match(line)
            if field_match and _normalize_field(field_match.group(1)) == "answer":
                return True
        return False

    # Study guides also contain numbered project lists without answers. Keep the
    # real Q&A blocks and ignore those, instead of falling back to sending the
    # entire PDF text to the model.
    qa_blocks = [block for block in blocks if contains_answer(block)]
    if not qa_blocks:
        return None

    chapter_style = style == "chapter_qa"
    rendered_blocks: list[str] = []
    for number, block in enumerate(qa_blocks, start=1):
        question = re.sub(r"^\s*#{1,6}\s*", "", block[0]).strip()
        question_text = re.sub(r"^\d+[.)]\s*", "", question).strip()
        items: list[tuple[str, str]] = []

        if chapter_style:
            title = question_text.rstrip("?.").strip().upper()
            items.append(("heading", f"QUESTION {number} - {title}"))
            lead = "Let's start with " if number == 1 else ""
            items.append(("speaker_a", f"{lead}Question {number}. {question_text}".strip()))
        else:
            items.append(("speaker_a", question))

        for line in block[1:]:
            stripped = line.strip()
            if stripped.startswith(("DOCUMENT:", "[PAGE ")) or _MARKDOWN_RULE.match(stripped):
                continue
            if stripped in {"**", "__", "```"}:
                continue
            if _PAGE_NUMBER.match(stripped) or stripped.casefold() in _SECTION_MARKERS:
                continue
            field_match = _QA_FIELD.match(line)
            if field_match:
                field = _normalize_field(field_match.group(1))
                text = field_match.group(2).strip()
                speaker = _FIELD_SPEAKERS.get(field)
                if speaker is None:
                    continue
                inline_reference = ""
                if field in ("reference", "page reference"):
                    text = text.rstrip(")").strip()
                else:
                    text, inline_reference = _extract_inline_reference(text)
                if chapter_style:
                    _, rendered = _chapter_field(field, text)
                    items.append((speaker, rendered))
                    if inline_reference:
                        items.append(_reference_item(inline_reference, chapter_style))
                else:
                    label = _FIELD_LABELS[field]
                    items.append((speaker, f"{label}: {text}".rstrip()))
                    if inline_reference:
                        items.append(_reference_item(inline_reference, chapter_style))
            elif stripped and items:
                cleaned, inline_reference = _extract_inline_reference(stripped)
                kind, value = items[-1]
                items[-1] = (kind, f"{value}\n{cleaned}".rstrip())
                if inline_reference:
                    items.append(_reference_item(inline_reference, chapter_style))

        rendered_items: list[str] = []
        seen_references: set[str] = set()
        for kind, value in items:
            text = value.strip()
            if not text:
                continue
            if text.casefold().startswith(("reference:", "page reference:")):
                reference_key = text.split(":", 1)[1].strip().casefold()
                if reference_key in seen_references:
                    continue
                seen_references.add(reference_key)
            if kind == "heading":
                rendered_items.append(f"### {text}")
            else:
                label = "HOST_A" if kind == "speaker_a" else "HOST_B"
                rendered_items.append(f"{label}: {text}")
        rendered_blocks.append("\n".join(rendered_items))

    script = "\n\n".join(rendered_blocks)
    if chapter_style and include_header:
        header = _chapter_header(chapter_title, podcast_title)
        if header:
            script = f"{header}\n\n{script}"
    return len(qa_blocks), script


def extract_question_titles(source: str) -> list[str]:
    lines = source.splitlines()
    starts = [
        index
        for index, line in enumerate(lines)
        if _QUESTION_START.match(line)
    ]
    titles: list[str] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(lines)
        block = lines[start:end]
        if not any(
            match
            and _normalize_field(match.group(1)) == "answer"
            for match in (_QA_FIELD.match(line) for line in block)
        ):
            continue
        question_lines = [
            re.sub(r"^\s*#{1,6}\s*", "", lines[start]).strip()
        ]
        for line in lines[start + 1 : end]:
            if _QA_FIELD.match(line):
                break
            if line.strip().startswith(("DOCUMENT:", "[PAGE ")) or line.strip() == "---":
                continue
            if line.strip():
                question_lines.append(line.strip())
        titles.append(" ".join(question_lines))
    return titles


def extract_page_titles(source: str) -> list[str]:
    candidates: list[str] = []
    for document in source.split("\n\n---\n\n"):
        in_first_page = False
        for line in document.splitlines():
            stripped = line.strip()
            if stripped.startswith("[PAGE "):
                if in_first_page:
                    break
                in_first_page = True
                continue
            if not in_first_page or _QUESTION_START.match(line):
                if in_first_page:
                    break
                continue
            if stripped and not stripped.startswith("DOCUMENT:"):
                candidates.append(stripped)

    chapter_titles = [
        re.sub(r"^(CHAPTER\s+[\w-]+\s*-\s*)(\S)", r"\1 \2", title, flags=re.IGNORECASE)
        for title in candidates
        if _CHAPTER_TITLE.match(title)
    ]
    other_titles = [
        title
        for title in candidates
        if not _CHAPTER_TITLE.match(title) and not _PAGE_NUMBER.match(title)
    ]
    return chapter_titles + other_titles


_SPEAKER_LINE = re.compile(
    r"^\s*(HOST[_ ]?[AB]|SPEAKER[- _]?[12])\s*:?\s*(.*)$",
    re.IGNORECASE,
)


def _normalize_speaker_line(line: str) -> str:
    """Ensure a model-authored turn has a HOST_A:/HOST_B: prefix for Piper."""
    match = _SPEAKER_LINE.match(line)
    if not match:
        return line
    key = re.sub(r"[^A-Z0-9]", "", match.group(1).upper())
    label = "HOST_B" if key in ("HOSTB", "SPEAKER2") else "HOST_A"
    text = match.group(2).strip()
    return f"{label}: {text}" if text else ""


def _intro_and_closing(text: str) -> tuple[str, str]:
    """Split the two model-authored lines into intro and closing turns."""
    lines = [
        _normalize_speaker_line(line.strip())
        for line in text.strip().splitlines()
        if line.strip()
        and not _MARKDOWN_HEADING.match(line.strip())
        and not _MARKDOWN_RULE.match(line.strip())
    ]
    lines = [line for line in lines if line]
    intro = next((line for line in lines if line.upper().startswith("HOST_A:")), "")
    closing = next((line for line in lines if line.upper().startswith("HOST_B:")), "")
    if not intro and lines:
        intro = lines[0]
    if not closing and len(lines) > 1:
        closing = lines[-1]
    return intro, closing


def draft_script(
    *,
    source: str,
    provider: Provider,
    model: str,
    template: str,
    subject: str = "",
    instructions: str,
    intro_instructions: str,
    dialog_instructions: str,
    previous_transcript: str = "",
    feedback: str = "",
    podcast_title: str = "",
) -> str:
    chapter_style = is_chapter_qa_template(template)
    page_titles = extract_page_titles(source)
    resolved_subject = subject.strip() or (page_titles[0] if page_titles else "")
    verbatim_qa = build_verbatim_qa(
        source,
        style="chapter_qa" if chapter_style else "default",
        chapter_title=resolved_subject,
        podcast_title=podcast_title,
        include_header=not chapter_style,
    )
    if verbatim_qa:
        question_count, protected_script = verbatim_qa
        question_titles = extract_question_titles(source)
        page_title_context = "\n".join(page_titles) or "No explicit page title detected."
        question_context = "\n".join(question_titles) or "No numbered question titles found."
        previous_intro = previous_transcript.strip()
        if chapter_style:
            marker = "### QUESTION 1 - "
            if marker in previous_intro:
                previous_intro = previous_intro.split(marker, 1)[0].strip()
            previous_intro = "\n".join(
                line
                for line in previous_intro.splitlines()
                if not _MARKDOWN_HEADING.match(line) and not _MARKDOWN_RULE.match(line)
            ).strip()
        elif previous_intro.endswith(protected_script):
            previous_intro = previous_intro[: -len(protected_script)].strip()
        subject_instruction = (
            f"Use this subject exactly: {resolved_subject}."
            if resolved_subject
            else (
                "Infer the central subject from the printed page title if present. "
                "If no title is available, infer it from the question titles below. "
                "Do not use a fixed or unrelated subject."
            )
        )
        chapter_note = (
            """
The application formats this as a two-speaker chapter study podcast: chapter
heading, one titled question per source item, and alternating HOST_A/HOST_B turns.
The HOST_B closing belongs at the very end, after all questions.
"""
            if chapter_style
            else ""
        )
        user_prompt = f"""Write a short podcast introduction and closing for this uploaded source.
{subject_instruction}
The HOST_A introduction must name the source's actual subject and explain what
the episode will cover. Keep the introduction focused on that subject.
{chapter_note}
Printed title or heading from the first PDF page:
{page_title_context}

Question titles from the PDF:
{question_context}

The application will append {question_count} numbered question-and-answer items
verbatim from the uploaded source, including their answers, explanations,
"Why correct" notes, references, and formulas. Do not reproduce, paraphrase,
summarize, reorder, or invent any of those source details.

Return exactly two speaker-labeled lines: one HOST_A introduction and one HOST_B
closing. Keep both generic and factual.
Skip bullet points, periods, and commas: do not read or write them in the script.

Requested format: {template}
Additional instructions for the introduction and closing: {instructions or "None"}
Intro instructions: {intro_instructions or "None"}
Dialogue instructions: {dialog_instructions or "None"}
Prior introduction and closing: {previous_intro or "None"}
Revision feedback for the introduction and closing: {feedback or "None"}
"""
    else:
        user_prompt = f"""Create a factual, engaging audio script based only on the supplied PDF text.

Format every spoken turn with exactly one prefix, HOST_A: or HOST_B:, followed by
the spoken text. Use multiple alternating turns, no markdown or stage directions.
Skip bullet points, periods, and commas: do not read or write them in the script.
The HOST_A introduction must name the subject: {subject or "infer it from the PDF"}.

Requested format: {template}
Subject: {subject or "Infer the subject from the PDF"}
Additional instructions: {instructions or "None"}
Intro instructions: {intro_instructions or "None"}
Dialogue instructions: {dialog_instructions or "None"}
"""
        if previous_transcript.strip() or feedback.strip():
            user_prompt += f"""
Revise the prior draft using the feedback below. Preserve factual accuracy.
Prior draft:
{previous_transcript or "(No prior draft)"}

Feedback:
{feedback or "(No additional feedback)"}
"""
        user_prompt += f"\nPDF source text:\n{source}"

    client = make_client(provider)
    system_prompt = (
        (
            f"Write a concise podcast introduction and closing about {resolved_subject}. "
            "Name that subject in the introduction. Do not alter source Q&A."
            if resolved_subject
            else (
                "Infer the actual subject from the supplied PDF title or question titles. "
                "Name it in the introduction. Do not alter source Q&A."
            )
        )
        if verbatim_qa
        else "You write clear, natural podcast scripts grounded only in "
        "provided source material. Do not invent facts."
    )
    try:
        result = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.7,
        )
    finally:
        client.close()

    text = result.choices[0].message.content if result.choices else None
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("The selected model returned an empty podcast draft.")
    if verbatim_qa:
        first_line = text.strip().splitlines()[0]
        if (
            not chapter_style
            and resolved_subject
            and resolved_subject.casefold() not in first_line.casefold()
        ):
            text = (
                f"HOST_A: Welcome to our podcast about {resolved_subject} in aviation. "
                "Today, we will explore the subject through the questions and answers ahead.\n"
                f"{text.strip()}"
            )
        if chapter_style:
            intro, closing = _intro_and_closing(text)
            parts: list[str] = []
            header = _chapter_header(resolved_subject, podcast_title)
            if header:
                parts.append(header)
            if intro:
                parts.append(intro)
            parts.append(verbatim_qa[1])
            if closing:
                parts.append(closing)
            return "\n\n".join(parts)
        return f"{text.strip()}\n\n{verbatim_qa[1]}"
    return text.strip()


def parse_dialogue(transcript: str) -> list[tuple[str, str]]:
    turns: list[tuple[str, str]] = []
    current_speaker = "speaker_a"
    for raw_line in transcript.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Formatting headings and rules are visual structure, not spoken lines.
        if _MARKDOWN_HEADING.match(line) or _MARKDOWN_RULE.match(line):
            continue
        match = _SPEAKER_PREFIX.match(line)
        if match:
            key = re.sub(r"[^A-Z0-9]", "", match.group(1).upper())
            current_speaker = _SPEAKER_NAMES.get(key, current_speaker)
            line = match.group(2).strip()
            if not line:
                continue
        if turns and turns[-1][0] == current_speaker:
            turns[-1] = (current_speaker, f"{turns[-1][1]}\n{line}")
        else:
            turns.append((current_speaker, line))
    return turns


def fetch_voices() -> list[str]:
    response = requests.get(f"{config.PIPER_URL}/voices", timeout=10)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("Piper returned an invalid voice list.")
    return sorted(str(name) for name in data if name)


def generate_audio(transcript: str, voice_a: str, voice_b: str) -> str:
    turns = parse_dialogue(transcript)
    if not turns:
        raise ValueError("The transcript has no spoken text.")

    voices = fetch_voices()
    if voice_a not in voices or voice_b not in voices:
        raise ValueError("Select voices that are available from the Piper service.")

    with tempfile.TemporaryDirectory(prefix="pdf2audio-") as temp_dir:
        temp_path = Path(temp_dir)
        audio_paths: list[Path] = []
        for index, (speaker, text) in enumerate(turns):
            voice = voice_a if speaker == "speaker_a" else voice_b
            response = requests.post(
                f"{config.PIPER_URL}/synthesize",
                json={"text": text, "voice": voice, "response_format": "wav"},
                timeout=config.PIPER_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            if not response.content:
                raise RuntimeError("Piper returned an empty audio segment.")
            path = temp_path / f"segment-{index:04d}.wav"
            path.write_bytes(response.content)
            audio_paths.append(path)

        filters = [
            f"[{index}:a]aformat=sample_rates=22050:channel_layouts=mono[a{index}]"
            for index in range(len(audio_paths))
        ]
        filters.append(
            "".join(f"[a{index}]" for index in range(len(audio_paths)))
            + f"concat=n={len(audio_paths)}:v=0:a=1[out]"
        )
        output_path = config.OUTPUT_DIR / f"{uuid.uuid4()}.mp3"
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        command = ["ffmpeg", "-y"]
        for path in audio_paths:
            command.extend(["-i", str(path)])
        command.extend(
            [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[out]",
                "-codec:a",
                "libmp3lame",
                "-q:a",
                "2",
                str(output_path),
            ]
        )
        try:
            subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=config.PIPER_TIMEOUT_SECONDS,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("The podcast container is missing ffmpeg.") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip()[-1000:]
            raise RuntimeError(f"Could not combine Piper audio: {detail}") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Audio generation timed out.") from exc

    return output_path.stem
