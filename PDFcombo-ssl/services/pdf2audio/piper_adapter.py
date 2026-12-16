import os
from pathlib import Path

import requests


PIPER_URL = os.getenv(
    "PIPER_URL",
    "http://piper-tts:5000"
).rstrip("/")


def synthesize(
    text,
    voice,
    length_scale,
    noise_scale,
    noise_w,
    output_file
):

    response = requests.post(
        f"{PIPER_URL}/synthesize",
        json={
            "text": text,
            "voice": voice,
            "length_scale":
                float(length_scale),
            "noise_scale":
                float(noise_scale),
            "noise_w_scale":
                float(noise_w)
        },
        timeout=1800
    )

    response.raise_for_status()

    output = Path(output_file)
    output.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    output.write_bytes(
        response.content
    )

    return str(output)


def list_voices(timeout=10):
    """Voices available on the existing Piper service (/voices)."""
    try:
        r = requests.get(f"{PIPER_URL}/voices", timeout=timeout)
        if r.status_code == 200 and isinstance(r.json(), dict):
            return sorted(r.json().keys())
    except Exception:
        pass
    return []
