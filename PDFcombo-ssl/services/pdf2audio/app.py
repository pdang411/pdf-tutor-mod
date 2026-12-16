import os
import tempfile

import gradio as gr

from pdf_processor import (
    cache_dir,
    clean_pdf_text,
    extract_marked_option_lines,
    fast_extract_pdf,
    ocr_available,
    save_sections,
    split_into_sections,
)

from ollama_adapter import ollama_generate
from podcast_engine import SYSTEM, generate_podcast
from audio_engine import build_podcast_audio
from piper_adapter import list_voices
from transcript_export import export_transcript
from question_extractor import (
    detect_question_count,
    extract_numbered_questions,
    questions_to_source,
)
from templates import INSTRUCTION_TEMPLATES

PDF2AUDIO_PORT = int(os.getenv("PDF2AUDIO_PORT", "8522"))
os.makedirs("/data/podcasts", exist_ok=True)

# Route large temp files to the /data volume (host disk).
TMP_DIR = os.getenv("TMPDIR", "/data/tmp")
os.makedirs(TMP_DIR, exist_ok=True)
tempfile.tempdir = TMP_DIR

MAX_UPLOAD_SIZE = os.getenv("PDF2AUDIO_MAX_UPLOAD_SIZE", "500mb")

VOICE_A_DEFAULT = os.getenv("PDF2AUDIO_VOICE_A", "en_US-amy-medium")
VOICE_B_DEFAULT = os.getenv("PDF2AUDIO_VOICE_B", "en_GB-alba-medium")
VOICE_FALLBACKS = ["en_US-amy-medium", "en_GB-alba-medium",
                   "en_US-lessac-medium", "en_US-kathleen-low"]

LLM_PROVIDER_DEFAULT = os.getenv("LLM_PROVIDER", "ollama").strip().lower()
OLLAMA_MODEL_DEFAULT = os.getenv("OLLAMA_MODEL", "qwen3-coder:latest").strip()
OLLAMA_BASE_URL_DEFAULT = os.getenv("OLLAMA_BASE_URL", "http://192.168.1.16:11434").strip()
OPENROUTER_MODEL_DEFAULT = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip()
OPENROUTER_API_KEY_DEFAULT = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_BASE_URL_DEFAULT = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").strip()


def generate_transcript_pipeline(
    pdf_path,
    template,
    instructions,
    max_questions=200,
    enable_ocr=False,
    ocr_zoom=2.0,
    provider=LLM_PROVIDER_DEFAULT,
    model="",
    api_key="",
    base_url="",
    progress=gr.Progress()
):
    if not pdf_path:
        raise gr.Error("Please upload a PDF first.")

    progress(0.10, desc="Extracting PDF text...")
    extracted = fast_extract_pdf(
        pdf_path,
        use_ocr=bool(enable_ocr),
        ocr_zoom=float(ocr_zoom or 2.0),
    )

    if not extracted.strip():
        raise gr.Error(
            "No extractable text was found. "
            "Enable OCR for scanned PDFs and try again."
        )

    progress(0.25, desc="Cleaning PDF text...")
    cleaned = clean_pdf_text(extracted)

    progress(0.40, desc="Caching PDF source...")
    folder = cache_dir(pdf_path)
    folder.mkdir(parents=True, exist_ok=True)

    (folder / "extracted.txt").write_text(
        extracted, encoding="utf-8"
    )
    (folder / "cleaned.txt").write_text(
        cleaned, encoding="utf-8"
    )

    progress(0.50, desc="Detecting questions...")
    max_q = int(max_questions or 200)
    marked_lines = extract_marked_option_lines(pdf_path)
    questions = extract_numbered_questions(
        extracted, max_questions=max_q,
        marked_lines=marked_lines,
    )
    q_count = len(questions)

    if q_count:
        source = questions_to_source(questions)
        progress(0.55, desc=f"Preparing {q_count} questions as source...")
    else:
        source = cleaned

    progress(0.60, desc="Preparing document sections...")
    sections = split_into_sections(source)
    save_sections(pdf_path, sections)

    source_block = "\n\n".join(
        f"SECTION {i + 1}\n{section}"
        for i, section in enumerate(sections)
    )

    llm_provider = (provider or LLM_PROVIDER_DEFAULT).strip().lower()
    llm_model = (model or (OPENROUTER_MODEL_DEFAULT if llm_provider == "openrouter" else OLLAMA_MODEL_DEFAULT)).strip()
    llm_base_url = (base_url or (OPENROUTER_BASE_URL_DEFAULT if llm_provider == "openrouter" else OLLAMA_BASE_URL_DEFAULT)).strip()
    llm_api_key = (api_key or OPENROUTER_API_KEY_DEFAULT).strip()

    progress(
        0.65,
        desc=f"Generating podcast transcript with {llm_provider}..."
    )

    transcript = generate_podcast(
        source_text=source_block,
        template=template,
        instructions=instructions,
        provider=llm_provider,
        model=llm_model,
        api_key=llm_api_key,
        base_url=llm_base_url,
    )

    progress(1.0, desc="Podcast transcript complete")

    ocr_note = (
        f" ✓ OCR enabled (zoom {float(ocr_zoom or 2.0):.1f})"
        if enable_ocr else ""
    )

    status = (
        "✓ PDF extracted\n"
        f"✓ PDF cleaned{ocr_note}\n"
        "✓ Source cached\n"
        f"✓ {q_count} questions detected (max {max_q})\n"
        f"✓ {len(sections)} sections prepared\n"
        f"✓ {llm_provider} transcript generated ({llm_model})"
    )

    return transcript, status, source_block


def regenerate_transcript(
    source_text,
    current_transcript,
    feedback,
    template,
    instructions,
    provider=LLM_PROVIDER_DEFAULT,
    model="",
    api_key="",
    base_url="",
    progress=gr.Progress()
):
    if not source_text:
        raise gr.Error(
            "Generate the initial transcript first."
        )

    if not current_transcript:
        raise gr.Error(
            "There is no transcript to regenerate."
        )

    llm_provider = (provider or LLM_PROVIDER_DEFAULT).strip().lower()
    llm_model = (model or (OPENROUTER_MODEL_DEFAULT if llm_provider == "openrouter" else OLLAMA_MODEL_DEFAULT)).strip()
    llm_base_url = (base_url or (OPENROUTER_BASE_URL_DEFAULT if llm_provider == "openrouter" else OLLAMA_BASE_URL_DEFAULT)).strip()
    llm_api_key = (api_key or OPENROUTER_API_KEY_DEFAULT).strip()

    progress(
        0.25,
        desc="Preparing transcript revision..."
    )

    prompt = f"""
Revise the podcast transcript using the
source material and user feedback.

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

    progress(
        0.50,
        desc=f"Regenerating transcript with {llm_provider}..."
    )

    revised = ollama_generate(
        prompt=prompt,
        system=SYSTEM,
        temperature=0.5,
        provider=llm_provider,
        model=llm_model,
        api_key=llm_api_key,
        base_url=llm_base_url,
    )

    progress(
        1.0,
        desc="Transcript revision complete"
    )

    return revised


def generate_podcast_audio(
    transcript,
    voice_a,
    voice_b,
    length_scale,
    noise_scale,
    noise_w,
    progress=gr.Progress()
):
    if not (transcript or "").strip():
        raise gr.Error(
            "Generate the podcast transcript first."
        )

    progress(0.05, desc="Starting audio generation...")
    progress(0.15, desc="Parsing transcript...")
    progress(0.30, desc="Generating Speaker 1 / Speaker 2 audio...")

    path, msg = build_podcast_audio(
        transcript, voice_a, voice_b,
        length_scale, noise_scale, noise_w)

    if path is None:
        raise gr.Error(msg)

    progress(0.85, desc="Combining audio with FFmpeg...")
    progress(1.0, desc="Podcast complete ✓")

    status = (
        "Starting audio generation...\n"
        "Parsing transcript...\n"
        "Generating Speaker 1 / Speaker 2 audio...\n"
        "Combining audio with FFmpeg...\n"
        f"Podcast complete ✓ — {msg}"
    )

    # Returned twice: player + download.
    return path, status, path


def download_transcript(transcript, fmt):
    if not (transcript or "").strip():
        raise gr.Error(
            "Generate the podcast transcript first."
        )

    return export_transcript(transcript, fmt)


voices = list_voices() or VOICE_FALLBACKS
if VOICE_A_DEFAULT not in voices:
    voices = [VOICE_A_DEFAULT] + voices
if VOICE_B_DEFAULT not in voices:
    voices = [VOICE_B_DEFAULT] + voices

_green_theme = gr.themes.Base(
    primary_hue=gr.themes.colors.emerald,
    secondary_hue=gr.themes.colors.teal,
    neutral_hue=gr.themes.colors.slate,
).set(
    body_background_fill="#0c141b",
    body_background_fill_dark="#0c141b",
    block_background_fill="#111d26",
    block_background_fill_dark="#111d26",
    input_background_fill="#172630",
    input_background_fill_dark="#172630",
    button_primary_background_fill="#6ee7c1",
    button_primary_background_fill_hover="#5bd4ae",
    button_primary_text_color="#09241e",
    button_primary_border_color="#6ee7c1",
)

with gr.Blocks(
    title="PDF2Audio Podcast Studio",
    theme=_green_theme,
    css="""
    .gradio-container { max-width: 100% !important; }
    """
) as demo:

    gr.Markdown("# PDF2Audio Podcast Studio")

    with gr.Group():
        gr.Markdown("## PDF Source")

        pdf_input = gr.File(
            label="Upload PDF",
            file_types=[".pdf"],
            type="filepath"
        )

        template_dropdown = gr.Dropdown(
            choices=list(INSTRUCTION_TEMPLATES.keys()),
            value="Podcast",
            label="Template"
        )

        max_questions_input = gr.Number(
            value=200,
            minimum=1,
            maximum=200,
            precision=0,
            label="Max questions to include (auto-detect, 1-200)"
        )

        with gr.Row():
            enable_ocr_input = gr.Checkbox(
                value=False,
                label="Enable OCR for scanned PDFs",
                info=(
                    "Falls back to Tesseract OCR when a page has no "
                    "text layer."
                ),
            )

            ocr_zoom_input = gr.Slider(
                minimum=1.0,
                maximum=4.0,
                value=2.0,
                step=0.5,
                label="OCR zoom (higher = more accurate, slower)",
            )

        if not ocr_available():
            gr.Markdown(
                "> **OCR unavailable:** Tesseract is not installed in "
                "this container. Enable OCR will have no effect."
            )

        podcast_instructions = gr.Textbox(
            label="Podcast Instructions",
            lines=5
        )

        gr.Markdown("### LLM Settings")
        with gr.Row():
            llm_provider_input = gr.Dropdown(
                choices=["ollama", "openrouter"],
                value=LLM_PROVIDER_DEFAULT if LLM_PROVIDER_DEFAULT in ["ollama", "openrouter"] else "ollama",
                label="Provider",
            )
            llm_model_input = gr.Textbox(
                value=OLLAMA_MODEL_DEFAULT if LLM_PROVIDER_DEFAULT == "ollama" else OPENROUTER_MODEL_DEFAULT,
                label="Model",
                placeholder="e.g. qwen3-coder:latest or openai/gpt-4o-mini",
            )
        with gr.Row():
            llm_api_key_input = gr.Textbox(
                value=OPENROUTER_API_KEY_DEFAULT,
                label="OpenRouter API Key",
                type="password",
                placeholder="Required for OpenRouter",
            )
            llm_base_url_input = gr.Textbox(
                value=OLLAMA_BASE_URL_DEFAULT if LLM_PROVIDER_DEFAULT == "ollama" else OPENROUTER_BASE_URL_DEFAULT,
                label="Base URL",
                placeholder="Ollama or OpenRouter base URL",
            )

        generate_transcript_button = gr.Button(
            "Generate Podcast Transcript",
            variant="primary",
            size="lg"
        )

    with gr.Group():
        gr.Markdown("## Process Status")

        transcript_status = gr.Textbox(
            value="Ready",
            lines=6,
            interactive=False
        )

    with gr.Group():
        gr.Markdown("## Podcast Transcript")

        transcript_output = gr.Textbox(
            lines=30,
            interactive=True
        )

        feedback_input = gr.Textbox(
            label="Feedback / Editing Instructions",
            lines=5
        )

        regenerate_button = gr.Button(
            "Regenerate Transcript"
        )

        with gr.Row():
            transcript_format = gr.Dropdown(
                choices=["docx", "pdf"],
                value="docx",
                label="Transcript Format"
            )

            transcript_download_button = gr.Button(
                "Download Transcript"
            )

        transcript_file = gr.File(
            label="Transcript File",
            type="filepath"
        )

    with gr.Group():
        gr.Markdown("## Voice Settings")

        speaker_1_voice = gr.Dropdown(
            label="Speaker 1 Voice",
            choices=voices,
            value=VOICE_A_DEFAULT,
            allow_custom_value=True
        )

        speaker_2_voice = gr.Dropdown(
            label="Speaker 2 Voice",
            choices=voices,
            value=VOICE_B_DEFAULT,
            allow_custom_value=True
        )

        length_scale = gr.Slider(
            0.50, 2.00, value=1.00,
            label="Length scale (pace)"
        )

        noise_scale = gr.Slider(
            0.00, 1.00, value=0.67,
            label="Noise scale"
        )

        noise_w = gr.Slider(
            0.00, 1.00, value=0.80,
            label="Noise_w"
        )

    with gr.Group():
        gr.Markdown("## Podcast Audio")

        generate_audio_button = gr.Button(
            "Generate Podcast Audio",
            variant="primary",
            size="lg"
        )

        audio_status = gr.Textbox(
            label="Audio Progress",
            lines=6,
            interactive=False
        )

        audio_output = gr.Audio(
            label="Final Podcast",
            type="filepath"
        )

        download = gr.File(
            label="Download",
            type="filepath"
        )

    prepared_source = gr.State("")

    generate_transcript_button.click(
        fn=generate_transcript_pipeline,
        inputs=[
            pdf_input,
            template_dropdown,
            podcast_instructions,
            max_questions_input,
            enable_ocr_input,
            ocr_zoom_input,
            llm_provider_input,
            llm_model_input,
            llm_api_key_input,
            llm_base_url_input,
        ],
        outputs=[
            transcript_output,
            transcript_status,
            prepared_source
        ],
        show_progress="full"
    )

    regenerate_button.click(
        fn=regenerate_transcript,
        inputs=[
            prepared_source,
            transcript_output,
            feedback_input,
            template_dropdown,
            podcast_instructions,
            llm_provider_input,
            llm_model_input,
            llm_api_key_input,
            llm_base_url_input,
        ],
        outputs=[transcript_output],
        show_progress="full"
    )

    transcript_download_button.click(
        fn=download_transcript,
        inputs=[
            transcript_output,
            transcript_format
        ],
        outputs=[transcript_file]
    )

    generate_audio_button.click(
        fn=generate_podcast_audio,
        inputs=[
            transcript_output,
            speaker_1_voice,
            speaker_2_voice,
            length_scale,
            noise_scale,
            noise_w
        ],
        outputs=[
            audio_output,
            audio_status,
            download
        ],
        show_progress="full"
    )

demo.launch(
    server_name="0.0.0.0",
    server_port=PDF2AUDIO_PORT,
    share=False,
    max_file_size=MAX_UPLOAD_SIZE,
    # /data is outside Gradio's default served locations —
    # allow it so the MP3 can play/download in the UI.
    allowed_paths=["/data"],
)
