import os
import re
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from piper_adapter import synthesize

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "/data/podcasts"))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

FFMPEG_BIN = os.getenv("FFMPEG_BIN", "ffmpeg")
MAX_PIPER_CHARS = int(os.getenv("PDF2AUDIO_MAX_PIPER_CHARS", "800"))
PARALLEL_WORKERS = int(os.getenv("PDF2AUDIO_PARALLEL_WORKERS", "4"))

_LINE_RE = re.compile(
    r"^\s*(HOST_A|HOST_B|LECTURER|NARRATOR|SPEAKER_1|SPEAKER_2|HOST|GUEST)\s*:\s*(.+)\s*$",
    re.IGNORECASE,
)


def parse_segments(transcript):
    """Split transcript into [{'speaker': 'HOST_A'|'HOST_B', 'text': ...}]."""
    segments = []
    for raw_line in (transcript or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _LINE_RE.match(line)
        if m:
            speaker = m.group(1).upper()
            if speaker in ("LECTURER", "NARRATOR", "HOST",
                           "SPEAKER_1"):
                speaker = "HOST_A"
            elif speaker in ("GUEST", "SPEAKER_2"):
                speaker = "HOST_B"
            segments.append({"speaker": speaker,
                             "text": m.group(2).strip()})
        elif segments:
            segments[-1]["text"] += " " + line
        else:
            segments.append({"speaker": "HOST_A", "text": line})
    return [s for s in segments if s["text"].strip()]


def split_for_tts(text, max_len=None):
    max_len = max_len or MAX_PIPER_CHARS
    parts = []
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
        text = text[cut:].lstrip(" .")
    return parts


def generate_speaker_audio(
    segments,
    voice_a,
    voice_b,
    length_scale,
    noise_scale,
    noise_w,
    output_dir
):

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    jobs = []

    for index, segment in enumerate(segments):

        voice = (
            voice_a
            if segment["speaker"]
            == "HOST_A"
            else voice_b
        )

        for chunk in split_for_tts(segment["text"]):
            output = (
                output_dir /
                f"segment_{len(jobs):05d}.wav"
            )

            jobs.append(
                (
                    chunk,
                    voice,
                    output
                )
            )

    def worker(job):

        text, voice, output = job

        synthesize(
            text,
            voice,
            length_scale,
            noise_scale,
            noise_w,
            str(output)
        )

        return output

    with ThreadPoolExecutor(
        max_workers=max(1, PARALLEL_WORKERS)
    ) as executor:

        # executor.map preserves input order.
        return [
            str(p) for p in
            executor.map(
                worker,
                jobs
            )
        ]


def combine_audio(
    wav_files,
    output_file
):

    output = Path(output_file)
    output.parent.mkdir(parents=True, exist_ok=True)

    manifest = (
        output.parent /
        "ffmpeg_concat.txt"
    )

    with manifest.open(
        "w",
        encoding="utf-8"
    ) as f:

        for wav in wav_files:

            path = Path(
                wav
            ).resolve()

            f.write(
                f"file '{path.as_posix()}'\n"
            )

    subprocess.run(
        [
            FFMPEG_BIN,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(manifest),
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(output)
        ],
        check=True
    )

    manifest.unlink(
        missing_ok=True
    )

    return str(output)


# Backwards-compatible alias (previous revision used make_mp3).
make_mp3 = combine_audio


def build_podcast_audio(transcript, voice_a, voice_b,
                        length_scale, noise_scale, noise_w):
    """Transcript -> parallel Piper segments -> combined MP3."""
    segments = parse_segments(transcript)
    if not segments:
        return None, "No speakable lines found in transcript."

    job = f"podcast_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    workdir = OUTPUT_DIR / job

    try:
        wav_files = generate_speaker_audio(
            segments, voice_a, voice_b,
            length_scale, noise_scale, noise_w, workdir)
        if not wav_files:
            return None, "Piper returned no audio."
        mp3_path = combine_audio(wav_files, str(OUTPUT_DIR / f"{job}.mp3"))
        return mp3_path, (
            f"Done: {len(wav_files)} segments -> "
            f"{Path(mp3_path).name}")
    except Exception as e:
        return None, f"Audio generation failed: {e}"
    finally:
        for name in ("segment_",):
            for p in workdir.glob(f"{name}*.wav"):
                try:
                    p.unlink()
                except Exception:
                    pass
        try:
            if workdir.is_dir() and not any(workdir.iterdir()):
                workdir.rmdir()
        except Exception:
            pass
