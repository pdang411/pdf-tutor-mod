# pdf-tutor-mod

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
2. Copy `env.template` to `.env` (do not overwrite an existing `.env`).
   Replace the placeholder `OPENROUTER_API_KEY` with your OpenRouter API key
   if using OpenRouter; otherwise leave it blank. Keep `.env` private.
   Configure Ollama as described below.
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

### Ollama configuration

Replace the example address with the network IP of your Ollama server.
The OpenAI-compatible endpoint ends in `/v1` (not `/vi`):

```text
OLLAMA_BASE_URL=http://192.168.X.X:11434/v1
CHAT_LLM_URL=http://192.168.X.X:11434/v1
DISTRIBUTOR_LLM_URL=http://192.168.X.X:11434/v1
OLLAMA_MCP_BASE_URL=http://192.168.X.X:11434
PDF_READER_LLM_URL=http://192.168.X.X:11434
PIPER_LLM_URL=http://192.168.X.X:11434
```

Add these settings to `.env`. Docker Compose uses these variables rather
than the template's `OLLAMA_ENDPOINT`. Set `PUBLIC_IP` to the address used
to access the HTTPS interfaces; the template's `HOST_IP` is not used by
Compose. See `.env.example` for the full set of options.

For applications running directly on the Ollama machine, the compatible
endpoint can be `http://localhost:11434/v1`. Inside a Docker container,
`localhost` refers to that container, not the host. On Docker Desktop,
`http://host.docker.internal:11434/v1` can reach Ollama on the host if
Ollama accepts connections from Docker.

See the [original README](PDFcombo-ssl/README.md) for detailed setup,
configuration, architecture, and troubleshooting.
