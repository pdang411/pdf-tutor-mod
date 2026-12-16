import functools
import io
import wave

import requests
from fastapi import HTTPException

from ..config import get_settings
from pipertalk.tts_utils import clean_text_for_tts

_session = requests.Session()


def health() -> dict:
    settings = get_settings()
    response = _session.get(f"{settings.tts_base_url}/health", timeout=5)
    response.raise_for_status()
    return response.json()


def voices() -> dict:
    settings = get_settings()
    response = _session.get(f"{settings.tts_base_url}/voices", timeout=5)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Piper returned an invalid voice list.")
    return data


def _split_text(text: str, max_chars: int) -> list[str]:
    parts = []
    while len(text) > max_chars:
        cut = max(
            text.rfind(". ", 0, max_chars),
            text.rfind("\n", 0, max_chars),
            text.rfind(" ", 0, max_chars),
        )
        if cut <= 0:
            cut = max_chars
        parts.append(text[:cut].strip())
        text = text[cut:].lstrip()
    if text.strip():
        parts.append(text.strip())
    return parts


@functools.lru_cache(maxsize=8)
def _synthesize_cached(text: str, voice: str, speaker_id: int | None,
                       length_scale: float | None, noise_scale: float | None,
                       noise_w_scale: float | None) -> bytes:
    settings = get_settings()
    wav_parts = []
    for part in _split_text(text, settings.tts_max_chars):
        payload = {"text": part, "response_format": "wav"}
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
        try:
            response = _session.post(
                f"{settings.tts_base_url}/synthesize",
                json=payload,
                timeout=settings.tts_timeout,
            )
            response.raise_for_status()
        except requests.Timeout as error:
            raise HTTPException(504, "Piper synthesis timed out.") from error
        except requests.RequestException as error:
            raise HTTPException(503, "Piper synthesis is unavailable.") from error
        wav_parts.append(response.content)
    if not wav_parts:
        raise HTTPException(422, "Synthesis text is empty.")
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        for index, wav_data in enumerate(wav_parts):
            with wave.open(io.BytesIO(wav_data), "rb") as source:
                if index == 0:
                    target.setparams(source.getparams())
                elif (
                    source.getframerate() != target.getframerate()
                    or source.getsampwidth() != target.getsampwidth()
                    or source.getnchannels() != target.getnchannels()
                ):
                    raise HTTPException(502, "Piper returned incompatible audio chunks.")
                target.writeframes(source.readframes(source.getnframes()))
    return output.getvalue()


def synthesize(
    text: str,
    voice: str | None = None,
    speaker_id: int | None = None,
    length_scale: float | None = None,
    noise_scale: float | None = None,
    noise_w_scale: float | None = None,
) -> bytes:
    cleaned = clean_text_for_tts(text)
    if not cleaned:
        raise HTTPException(422, "Text is required.")
    settings = get_settings()
    if len(cleaned) > settings.tts_max_chars * 10:
        raise HTTPException(413, "Text exceeds the TTS size limit.")
    return _synthesize_cached(
        cleaned, voice or "", speaker_id, length_scale, noise_scale, noise_w_scale
    )
