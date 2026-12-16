# PDF Tutor and Audio PDF Reader

A PDF reading and study workspace with Piper text-to-speech, flashcards,
quizzes, chat, and PDF-to-podcast generation. This project builds on the
existing [Audio PDF Reader](PDFcombo-ssl/README.md).

## New GUI

The PDF Reader, Chat Assistant, and PDF2Audio Podcast Maker have standalone
FastAPI web interfaces with a consistent green theme. The study workspace
also includes a flashcard generator and a separate quiz interface.

## PDF2Audio Podcast Maker

The new PDF2Audio module turns PDFs into podcast scripts and audio. Choose
Ollama or OpenRouter for script generation, select a podcast format and
Piper voices, edit the transcript, and download the generated MP3. An
optional subject field overrides automatic subject detection.

For numbered question-and-answer PDFs, the module preserves the extracted
question, answer, explanation, reference, and formula text while generating
an introduction and closing. Review the transcript and audio against the
source PDF for accuracy.

## Quick start

1. Install Docker and Docker Compose.
2. Copy `.env.example` to `.env` and adjust the Ollama endpoints and
   `PUBLIC_IP` for your setup. Add `OPENROUTER_API_KEY` only if using
   OpenRouter; keep `.env` private.
3. From this repository's root, run:

   ```sh
   docker compose up --build
   ```

4. Open the desired interface:

   | Service | URL |
   | --- | --- |
   | PDF Reader | https://localhost:8501 |
   | Flash Generator | http://localhost:8535 |
   | PDF Quiz Tutor | https://localhost:8536 |
   | Chat Assistant | https://localhost:8520 |
   | PDF2Audio Podcast Maker | http://localhost:8522 |
   | Piper TTS voice setup | http://localhost:5000/ui |

Download a Piper voice through the voice setup UI before generating audio.
HTTPS services use self-signed certificates; microphone use may require
trusting them. These apps do not provide login, so do not expose them to
untrusted users.

See the [original README](PDFcombo-ssl/README.md) for detailed setup,
configuration, architecture, and troubleshooting.
