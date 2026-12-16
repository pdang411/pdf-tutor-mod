"""Core services for the standalone PDF Audiobook Reader.

This module contains the Python logic that used to live in the Streamlit
``app.py`` (PDF extraction, Piper TTS, voice commands, OCR), rewritten without
any Streamlit dependency so it can be served by FastAPI.

It is used only by :mod:`pdf_reader_app`.
"""

from __future__ import annotations

import logging
import os
import re
import struct
import threading
import time
import uuid
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

import PyPDF2
import fitz  # PyMuPDF
import requests
from pydub import AudioSegment
from pydub.utils import which

from pipertalk.tts_utils import clean_text_for_tts, pcm_to_wav

try:
    from PIL import Image
except Exception:  # pragma: no cover - optional dependency
    Image = None

try:
    import pytesseract
except Exception:  # pragma: no cover - optional dependency
    pytesseract = None

from .config import (
    LLM_BASE_URL,
    LLM_MODEL,
    LLM_TIMEOUT,
    LOCAL_PDF_DIR,
    MAX_UPLOAD_MB,
    PDF_RENDER_ZOOM,
    TESSERACT_PATH,
    TTS_BASE_URL,
    TTS_MAX_CHARS,
    TTS_TIMEOUT,
)

log = logging.getLogger("pdf_reader_app.services")


# ---------------------------------------------------------------------------
# Runtime setup
# ---------------------------------------------------------------------------
def setup_ffmpeg() -> None:
    """Locate an ffmpeg binary for pydub (imageio-ffmpeg, env var, or PATH)."""
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            AudioSegment.converter = exe
            return
    except Exception:
        pass

    env_ff = os.environ.get("FFMPEG_PATH")
    if env_ff and os.path.isfile(env_ff):
        AudioSegment.converter = env_ff
        return

    sys_ff = which("ffmpeg") or which("avconv")
    if sys_ff:
        AudioSegment.converter = sys_ff
        return

    for candidate in (
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
        os.path.join(os.getcwd(), ".venv", "Scripts", "ffmpeg.exe"),
    ):
        try:
            if os.path.isfile(candidate):
                AudioSegment.converter = candidate
                return
        except Exception:
            continue


def ffmpeg_available() -> bool:
    converter = getattr(AudioSegment, "converter", None)
    return bool(
        (converter and os.path.isfile(converter))
        or which("ffmpeg")
        or which("avconv")
    )


# ---------------------------------------------------------------------------
# In-memory document store
# ---------------------------------------------------------------------------
class DocumentStore:
    """Thread-safe store of PDF bytes keyed by a short opaque id."""

    def __init__(self) -> None:
        self._items: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def put(
        self,
        data: bytes,
        name: str,
        source: str = "upload",
        path: Path | None = None,
    ) -> str:
        doc_id = uuid.uuid4().hex
        with self._lock:
            self._items[doc_id] = {
                "id": doc_id,
                "name": name,
                "source": source,
                "path": str(path) if path else None,
                "bytes": data,
                "created_at": time.time(),
            }
        return doc_id

    def get(self, doc_id: str) -> dict[str, Any]:
        with self._lock:
            item = self._items.get(doc_id)
        if item is None:
            raise KeyError(f"Unknown document id: {doc_id}")
        return item

    def get_bytes(self, doc_id: str) -> bytes:
        item = self.get(doc_id)
        data = item.get("bytes")
        if data:
            return data
        path = item.get("path")
        if path and os.path.isfile(path):
            with open(path, "rb") as handle:
                return handle.read()
        raise KeyError(f"PDF data is no longer available for: {doc_id}")

    def delete(self, doc_id: str) -> None:
        with self._lock:
            self._items.pop(doc_id, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


documents = DocumentStore()


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------
@lru_cache(maxsize=48)
def pdf_page_count(pdf_bytes: bytes) -> int:
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            return doc.page_count
    except Exception as exc:
        log.warning("PyMuPDF page count failed: %s", exc)
    try:
        return len(PyPDF2.PdfReader(BytesIO(pdf_bytes)).pages)
    except Exception as exc:
        log.warning("PyPDF2 page count failed: %s", exc)
        return 0


@lru_cache(maxsize=48)
def pdf_bookmarks(pdf_bytes: bytes) -> list[dict[str, Any]]:
    """Return the PDF outline as ``{title, page}`` entries (0-based pages)."""
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            result = []
            for item in doc.get_toc():
                level, title, page_number = item[:3]
                result.append(
                    {
                        "level": int(level),
                        "title": str(title).strip(),
                        "page": int(page_number) - 1,
                    }
                )
            return result
    except Exception as exc:
        log.warning("Bookmark extraction failed: %s", exc)
        return []


def ocr_image_to_text(image_bytes: bytes) -> str:
    if pytesseract is None or Image is None:
        return ""
    try:
        if TESSERACT_PATH:
            pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH
        image = Image.open(BytesIO(image_bytes))
        return pytesseract.image_to_string(image).strip()
    except Exception as exc:
        log.warning("OCR failed: %s", exc)
        return ""


def ocr_pdf_page(pdf_bytes: bytes, page_index: int, zoom: float = 2.0) -> str:
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            page = doc.load_page(page_index)
            pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            return ocr_image_to_text(pixmap.tobytes("png"))
    except Exception as exc:
        log.warning("Page OCR failed: %s", exc)
        return ""


def pdf_page_text(pdf_bytes: bytes, page_index: int, use_ocr: bool = False) -> str:
    text = ""
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            if 0 <= page_index < doc.page_count:
                text = doc.load_page(page_index).get_text("text") or ""
    except Exception as exc:
        log.warning("PyMuPDF page text failed: %s", exc)
        try:
            reader = PyPDF2.PdfReader(BytesIO(pdf_bytes))
            if 0 <= page_index < len(reader.pages):
                text = reader.pages[page_index].extract_text() or ""
        except Exception as exc2:
            log.warning("PyPDF2 page text failed: %s", exc2)

    if use_ocr and pytesseract is not None:
        ocr_text = ocr_pdf_page(pdf_bytes, page_index)
        if ocr_text.strip():
            text = ocr_text
    return text


@lru_cache(maxsize=96)
def pdf_page_image(pdf_bytes: bytes, page_index: int, zoom: float = PDF_RENDER_ZOOM):
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            page = doc.load_page(page_index)
            pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            return pixmap.tobytes("png")
    except Exception as exc:
        log.warning("Page render failed: %s", exc)
        return None


def list_local_pdfs() -> list[dict[str, Any]]:
    directory = Path(LOCAL_PDF_DIR)
    if not directory.is_dir():
        return []
    result = []
    for path in sorted(directory.glob("*.pdf"), key=lambda p: p.name.lower()):
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        result.append({"name": path.name, "size": size, "path": str(path)})
    return result


# ---------------------------------------------------------------------------
# Piper TTS
# ---------------------------------------------------------------------------
class PiperHTTPClient:
    """Small HTTP client for the Piper ``/synthesize`` endpoint."""

    def __init__(self, base_url: str = TTS_BASE_URL, timeout: int = TTS_TIMEOUT):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=1, pool_maxsize=4, max_retries=1
        )
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

    def synthesize(
        self,
        text: str,
        voice: str | None = None,
        speaker_id: int | None = None,
        length_scale: float | None = None,
        noise_scale: float | None = None,
        noise_w_scale: float | None = None,
    ) -> bytes:
        payload: dict[str, Any] = {"text": text, "response_format": "pcm"}
        if voice:
            payload["voice"] = voice
        if speaker_id is not None:
            payload["speaker_id"] = speaker_id
        if length_scale is not None:
            payload["length_scale"] = length_scale
        if noise_scale is not None:
            payload["noise_scale"] = noise_scale
        if noise_w_scale is not None:
            payload["noise_w_scale"] = noise_w_scale
        response = self._session.post(
            f"{self.base_url}/synthesize", json=payload, timeout=self.timeout
        )
        response.raise_for_status()
        sample_rate = int(response.headers.get("X-Piper-Sample-Rate", 22050))
        return pcm_to_wav(response.content, sample_rate)


_piper_client: PiperHTTPClient | None = None
_piper_lock = threading.Lock()


def get_piper_client() -> PiperHTTPClient:
    global _piper_client
    if _piper_client is None:
        with _piper_lock:
            if _piper_client is None:
                _piper_client = PiperHTTPClient()
    return _piper_client


_voices_cache: dict[str, Any] = {"at": 0.0, "data": {}}


def fetch_voices() -> dict[str, Any]:
    now = time.time()
    if _voices_cache["data"] and now - _voices_cache["at"] < 30:
        return _voices_cache["data"]
    try:
        response = requests.get(f"{TTS_BASE_URL}/voices", timeout=5)
        if response.status_code == 200 and isinstance(response.json(), dict):
            _voices_cache["data"] = response.json()
            _voices_cache["at"] = now
            return _voices_cache["data"]
    except Exception as exc:
        log.debug("Voice fetch failed: %s", exc)
    return _voices_cache.get("data", {})


def tts_health() -> str:
    try:
        response = requests.get(f"{TTS_BASE_URL}/health", timeout=3)
        return "ok" if response.json().get("status") == "ok" else "degraded"
    except Exception:
        return "unreachable"


def split_text(text: str, max_len: int) -> list[str]:
    parts: list[str] = []
    while text:
        if len(text) <= max_len:
            parts.append(text)
            break
        cut = text.rfind(". ", 0, max_len)
        if cut == -1:
            cut = text.rfind("\n", 0, max_len)
        if cut == -1:
            cut = text.rfind(" ", 0, max_len)
        if cut == -1:
            cut = max_len
        part = text[:cut].strip()
        if part:
            parts.append(part)
        text = text[cut:].lstrip()
    return parts


@lru_cache(maxsize=20)
def _synthesize_cached(
    clean_text: str,
    voice: str | None,
    speaker_id: int | None,
    length_scale: float | None,
    noise_scale: float | None,
    noise_w_scale: float | None,
) -> bytes:
    if not clean_text.strip():
        return b""

    client = get_piper_client()

    def synth(value: str) -> bytes:
        return client.synthesize(
            value,
            voice=voice,
            speaker_id=speaker_id,
            length_scale=length_scale,
            noise_scale=noise_scale,
            noise_w_scale=noise_w_scale,
        )

    if len(clean_text) <= TTS_MAX_CHARS:
        return synth(clean_text)

    pcm_parts: list[bytes] = []
    sample_rate = 22050
    for chunk in split_text(clean_text, TTS_MAX_CHARS):
        wav = synth(chunk)
        if len(wav) <= 44:
            continue
        if not pcm_parts:
            sample_rate = struct.unpack_from("<I", wav, 24)[0]
        pcm_parts.append(wav[44:])
    if not pcm_parts:
        return b""
    return pcm_to_wav(b"".join(pcm_parts), sample_rate)


@lru_cache(maxsize=32)
def _audio_with_rate(clean_text: str, rate: float, *settings: Any):
    """Synthesize and apply playback speed. ``settings`` mirrors synth kwargs."""
    audio_bytes = _synthesize_cached(clean_text, *settings)
    if not audio_bytes:
        return None
    if abs(rate - 1.0) < 1e-6:
        return audio_bytes
    try:
        audio = AudioSegment.from_file(BytesIO(audio_bytes), format="wav")
        audio = audio._spawn(
            audio.raw_data, overrides={"frame_rate": int(audio.frame_rate * rate)}
        )
        audio = audio.set_frame_rate(44100)
        output = BytesIO()
        audio.export(output, format="wav")
        return output.getvalue()
    except Exception as exc:
        log.warning("Playback speed adjustment failed: %s", exc)
        return audio_bytes


def synthesize_speech(
    text: str,
    rate: float = 1.0,
    voice: str | None = None,
    speaker_id: int | None = None,
    length_scale: float | None = None,
    noise_scale: float | None = None,
    noise_w_scale: float | None = None,
) -> bytes | None:
    """Public entry point: clean text, synthesize, apply speed, return WAV."""
    if not text or not str(text).strip():
        return None
    clean_text = clean_text_for_tts(str(text))
    if not clean_text:
        return None
    try:
        rate_value = float(rate)
    except (TypeError, ValueError):
        rate_value = 1.0
    settings = (voice, speaker_id, length_scale, noise_scale, noise_w_scale)
    return _audio_with_rate(clean_text, rate_value, *settings)


# ---------------------------------------------------------------------------
# Voice commands (ported from the previous reader, framework independent)
# ---------------------------------------------------------------------------
_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "twenty": "20", "thirty": "30", "forty": "40",
    "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
    "ninety": "90",
}


def parse_voice_command(command: str) -> dict[str, Any]:
    """Parse a natural-language reader command into a JSON action."""
    value = command.lower().strip()
    if value.startswith("pdf "):
        value = value[4:].strip()
    elif value.startswith("pdf"):
        value = value[3:].strip()
    if not value:
        return {"type": "unknown", "text": ""}

    for word, digit in _NUMBER_WORDS.items():
        value = re.sub(r"\b" + word + r"\b", digit, value)

    has_read = bool(
        re.search(r"read|play|speak|repeat|reread|start|narrate|listen", value)
    )

    if match := re.search(r"(?:go\s+)?chapter\s*(\d+)", value):
        return {"type": "chapter_num", "value": int(match.group(1))}
    if re.search(r"(?:next|forward)\s+chapter", value):
        return {"type": "next_chapter"}
    if re.search(r"(?:prev|previous|back)\s+chapter", value):
        return {"type": "prev_chapter"}
    if "chapter" in value:
        return {"type": "chapter_name", "text": value}

    for pattern in (r"page\s*(\d+)", r"go\s+to\s+(\d+)", r"(?:^|\s)(\d+)$"):
        if match := re.search(pattern, value):
            action: dict[str, Any] = {"type": "page", "value": int(match.group(1))}
            if has_read:
                action["read_after"] = True
            return action

    if re.search(r"next|forward|turn|flip", value):
        return {"type": "next"}
    if re.search(r"prev|previous|back", value):
        return {"type": "prev"}
    if match := re.search(r"speed\s*([\d.]+)", value):
        return {"type": "speed", "value": float(match.group(1))}
    if has_read:
        return {"type": "read"}
    return {"type": "unknown", "text": value}


def llm_generate(prompt: str) -> str:
    """Send an unknown voice command to the optional Ollama service."""
    try:
        response = requests.post(
            f"{LLM_BASE_URL}/api/generate",
            json={"model": LLM_MODEL, "prompt": prompt, "stream": False},
            timeout=LLM_TIMEOUT,
        )
        response.raise_for_status()
        return response.json().get("response", "")
    except Exception as exc:
        raise RuntimeError(f"LLM request failed: {exc}") from exc
