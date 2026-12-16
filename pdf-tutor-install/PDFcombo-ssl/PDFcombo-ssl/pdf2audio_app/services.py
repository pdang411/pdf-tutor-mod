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
_SPEAKER_PREFIX = re.compile(
    r"^\s*\*{0,2}\s*(HOST[_ ]?[AB]|SPEAKER[- _]?[12])\s*\*{0,2}\s*:\s*(.*)$",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(r"^\s*(?:#{1,6}\s*)?(\d+)[.)]\s*(.+?)\s*$")
_QA_FIELD = re.compile(
    r"^\s*(Answer|Explanation|Why correct|Reference|Formula)\s*:\s*(.*)$",
    re.IGNORECASE,
)
_SPEAKER_NAMES = {
    "HOSTA": "speaker_a",
    "HOSTB": "speaker_b",
    "SPEAKER1": "speaker_a",
    "SPEAKER2": "speaker_b",
}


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


def build_verbatim_qa(source: str) -> tuple[int, str] | None:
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
            if field_match and field_match.group(1).lower() == "answer":
                return True
        return False

    if any(not contains_answer(block) for block in blocks):
        return None

    field_speakers = {
        "answer": "speaker_b",
        "explanation": "speaker_a",
        "why correct": "speaker_b",
        "reference": "speaker_a",
        "formula": "speaker_b",
    }
    rendered_blocks: list[str] = []
    for block in blocks:
        question = re.sub(r"^\s*#{1,6}\s*", "", block[0]).strip()
        sections: list[tuple[str, list[str]]] = [("speaker_a", [question])]

        for line in block[1:]:
            if line.strip().startswith(("DOCUMENT:", "[PAGE ")) or line.strip() == "---":
                continue
            if line.strip() in {"**", "__", "```"}:
                continue
            field_match = _QA_FIELD.match(line)
            if field_match:
                speaker = field_speakers[field_match.group(1).lower()]
                sections.append((speaker, [line.strip()]))
            elif line.strip():
                sections[-1][1].append(line.strip())

        rendered_sections = []
        for speaker, section_lines in sections:
            text = "\n".join(section_lines).strip()
            if text:
                label = "HOST_A" if speaker == "speaker_a" else "HOST_B"
                rendered_sections.append(f"{label}: {text}")
        rendered_blocks.append("\n".join(rendered_sections))

    return len(blocks), "\n\n".join(rendered_blocks)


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
    titles: list[str] = []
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
                titles.append(stripped)
    return titles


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
) -> str:
    verbatim_qa = build_verbatim_qa(source)
    if verbatim_qa:
        question_count, protected_script = verbatim_qa
        question_titles = extract_question_titles(source)
        page_titles = extract_page_titles(source)
        resolved_subject = subject.strip() or (page_titles[0] if page_titles else "")
        page_title_context = "\n".join(page_titles) or "No explicit page title detected."
        question_context = "\n".join(question_titles) or "No numbered question titles found."
        previous_intro = previous_transcript.strip()
        if previous_intro.endswith(protected_script):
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
        user_prompt = f"""Write a short podcast introduction and closing for this uploaded source.
{subject_instruction}
The HOST_A introduction must name the source's actual subject and explain what
the episode will cover. Keep the introduction focused on that subject.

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
        if resolved_subject and resolved_subject.casefold() not in first_line.casefold():
            text = (
                f"HOST_A: Welcome to our podcast about {resolved_subject} in aviation. "
                "Today, we will explore the subject through the questions and answers ahead.\n"
                f"{text.strip()}"
            )
        return f"{text.strip()}\n\n{verbatim_qa[1]}"
    return text.strip()


def parse_dialogue(transcript: str) -> list[tuple[str, str]]:
    turns: list[tuple[str, str]] = []
    current_speaker = "speaker_a"
    for raw_line in transcript.splitlines():
        line = raw_line.strip()
        if not line:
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
