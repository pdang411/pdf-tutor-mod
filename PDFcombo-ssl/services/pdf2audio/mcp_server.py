import os
from pathlib import Path
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from pdf_processor import (
    fast_extract_pdf,
    clean_pdf_text,
    split_into_sections,
    save_sections,
    cache_dir,
    extract_marked_option_lines,
)
from podcast_engine import generate_podcast, SYSTEM
from ollama_adapter import ollama_generate
from audio_engine import build_podcast_audio
from piper_adapter import list_voices
from transcript_export import export_transcript
from question_extractor import (
    detect_question_count,
    extract_numbered_questions,
    questions_to_source,
)

DATA_ROOT = Path(
    os.getenv("PDF2AUDIO_DATA_ROOT", "/data")
).resolve()

PODCAST_DIR = Path(
    os.getenv("OUTPUT_DIR", "/data/podcasts")
).resolve()

def _allowed_hosts():
    # Docker DNS names (any port) + loopback, so cooperating
    # containers on the bridge can reach this server. Extra names
    # via MCP_ALLOWED_HOSTS="host1:*,host2:*".
    hosts = ["localhost:*", "127.0.0.1:*",
             "pdf2audio-mcp-http:*", "pdf2audio-mcp-sse:*",
             "mcp-distributor:*"]
    extra = os.getenv("MCP_ALLOWED_HOSTS", "")
    hosts += [h.strip() for h in extra.split(",") if h.strip()]
    return hosts


mcp = FastMCP(
    "pdf2audio",
    instructions=(
        "PDF2Audio MCP server. Use "
        "pdf2audio_generate_transcript for the complete "
        "extract-clean-section-generate workflow, then "
        "pdf2audio_generate_audio for final audio."
    ),
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts(),
    ),
)

def safe_path(value: str) -> Path:
    p = Path(value).expanduser().resolve()
    if not (p == DATA_ROOT or DATA_ROOT in p.parents):
        raise ValueError(
            f"Path is outside PDF2Audio data root: {p}"
        )
    return p

def resolve_pdf(pdf_path: str) -> Path:
    p = safe_path(pdf_path)
    if not p.is_file():
        raise FileNotFoundError(f"PDF not found: {p}")
    if p.suffix.lower() != ".pdf":
        raise ValueError("Input must be a PDF file.")
    return p

@mcp.tool()
def pdf2audio_generate_transcript(
    pdf_path: str,
    template: str = "Podcast",
    instructions: str = "",
    max_questions: int = 200,
    use_ocr: bool = False,
    ocr_zoom: float = 2.0,
) -> dict:
    """One call: extract -> clean -> sections/chunks -> transcript.

    For quiz-style PDFs, numbered questions are auto-detected and capped
    at ``max_questions`` (1-200) so every question is covered. Set
    ``use_ocr`` for scanned/image-only PDFs (falls back to Tesseract).
    """
    pdf = resolve_pdf(pdf_path)

    max_q = max(1, min(int(max_questions or 200), 200))

    extracted = fast_extract_pdf(
        str(pdf),
        use_ocr=bool(use_ocr),
        ocr_zoom=float(ocr_zoom or 2.0),
    )
    if not extracted.strip():
        raise ValueError(
            "No extractable text was found. Try use_ocr=true."
        )

    cleaned = clean_pdf_text(extracted)

    folder = cache_dir(str(pdf))
    folder.mkdir(parents=True, exist_ok=True)

    (folder / "extracted.txt").write_text(
        extracted, encoding="utf-8"
    )
    (folder / "cleaned.txt").write_text(
        cleaned, encoding="utf-8"
    )

    questions = extract_numbered_questions(
        extracted, max_questions=max_q,
        marked_lines=extract_marked_option_lines(str(pdf)),
    )
    q_count = len(questions)
    detected = detect_question_count(extracted, max_questions=200)

    source = questions_to_source(questions) if q_count else cleaned

    sections = split_into_sections(source)
    save_sections(str(pdf), sections)

    source_block = "\n\n".join(
        f"SECTION {i + 1}\n{section}"
        for i, section in enumerate(sections)
    )

    transcript = generate_podcast(
        source_text=source_block,
        template=template,
        instructions=instructions,
    )

    return {
        "ok": True,
        "pdf": str(pdf),
        "questions_detected": int(detected),
        "questions_used": int(q_count),
        "max_questions": int(max_q),
        "sections": len(sections),
        "transcript": transcript,
        "cache": str(folder),
        "next_step": "Call pdf2audio_generate_audio.",
    }

@mcp.tool()
def pdf2audio_regenerate_transcript(
    source_text: str,
    current_transcript: str,
    feedback: str,
    template: str = "Podcast",
    instructions: str = "",
) -> dict:
    """Revise transcript without repeating PDF extraction."""
    if not current_transcript.strip():
        raise ValueError("Current transcript is empty.")

    prompt = f"""
Revise the podcast transcript using the source material.

SOURCE:
{source_text}

CURRENT TRANSCRIPT:
{current_transcript}

USER FEEDBACK:
{feedback}

TEMPLATE:
{template}

ADDITIONAL INSTRUCTIONS:
{instructions}

Preserve factual accuracy.
Return only the revised transcript.
"""

    revised = ollama_generate(
        prompt=prompt,
        system=SYSTEM,
        temperature=0.5,
    )

    return {
        "ok": True,
        "transcript": revised,
    }

@mcp.tool()
def pdf2audio_generate_audio(
    transcript: str,
    voice_a: str = "en_US-amy-medium",
    voice_b: str = "en_GB-alba-medium",
    length_scale: float = 1.0,
    noise_scale: float = 0.67,
    noise_w: float = 0.80,
) -> dict:
    """Generate final podcast MP3 from transcript."""
    if not transcript.strip():
        raise ValueError("Transcript is empty.")

    path, message = build_podcast_audio(
        transcript,
        voice_a,
        voice_b,
        length_scale,
        noise_scale,
        noise_w,
    )

    if path is None:
        raise RuntimeError(message)

    return {
        "ok": True,
        "audio_path": str(path),
        "message": message,
    }

@mcp.tool()
def pdf2audio_export_transcript(
    transcript: str,
    fmt: str = "docx",
) -> dict:
    """Export transcript as DOCX or PDF."""
    fmt = fmt.lower().strip()

    if fmt not in {"docx", "pdf"}:
        raise ValueError("Format must be docx or pdf.")

    path = export_transcript(transcript, fmt)

    return {
        "ok": True,
        "file_path": str(path),
        "format": fmt,
    }

@mcp.tool()
def pdf2audio_list_voices() -> dict:
    """List Piper voices."""
    return {
        "ok": True,
        "voices": list_voices(),
    }

@mcp.tool()
def pdf2audio_health() -> dict:
    """Return runtime configuration."""
    return {
        "ok": True,
        "data_root": str(DATA_ROOT),
        "podcast_dir": str(PODCAST_DIR),
        "ollama_base_url": os.getenv(
            "OLLAMA_BASE_URL", ""
        ),
        "ollama_model": os.getenv(
            "OLLAMA_MODEL", ""
        ),
        "piper_url": os.getenv(
            "PIPER_URL", ""
        ),
    }
