# Install on another PC

This folder contains the full stack: nine Docker services started by default,
one optional stdio MCP service, and a clean, empty workspace.
No existing decks, databases, PDFs, or Piper voice models are included.

## Requirements

- Docker Desktop with Linux containers and Docker Compose.
- Internet access for the first image builds and Piper voice download.
- Available ports 5000, 7860, 8501, 8520, 8522, 8523, 8524, 8535, and 8536.
  The optional stdio MCP profile does not publish a port.
- An Ollama server reachable from Docker for flashcard generation. The default
  model is `qwen3-coder:latest`; install that model on the Ollama server.
  Alternatively, use an OpenRouter API key for flashcard generation. The
  quiz itself does not require either provider.

## Clean transfer to a new device

Run this from PowerShell in the `pdf-tutor-install` folder:

```powershell
.\make-clean-install.ps1 -Zip -Force
```

It creates `pdf-tutor-install-clean` and `pdf-tutor-install-clean.zip` beside
this folder. The package contains code only: no SQLite databases, PDFs, Piper
voice models, `.env`, browser data, or generated quiz decks. It does not delete
anything from the folder you are copying.

If you copy the folder manually instead, delete these before transferring:

```powershell
Remove-Item workspace\flash-gen-data\* -Recurse -Force
Remove-Item workspace\pdf-tutor-data\* -Recurse -Force
Remove-Item workspace\flashcard\* -Recurse -Force
Remove-Item PDFcombo-ssl\data\* -Recurse -Force
Remove-Item .env -Force
```

Never copy `*.sqlite3`, `original.pdf`, old `workspace\*\library` folders, or
old exported decks. After a reinstall, refresh the browser tab. Flash Generator
now clears a deleted deck ID automatically; if you see a stale "Deck not found"
message, reload `http://localhost:8535` and generate the deck again.

## Setup

1. Copy this entire folder to the new PC and open a terminal in it.
2. Copy `.env.example` to `.env`. Set `OLLAMA_BASE_URL` to the reachable
   Ollama OpenAI-compatible endpoint, ending in `/v1`. For an Ollama server on
   the Docker Desktop host, this may be `http://host.docker.internal:11434/v1`;
   configure Ollama to accept connections from Docker. Keep
   `OLLAMA_MODEL=qwen3-coder:latest` unless you want another model.
   To use OpenRouter, also set `OPENROUTER_API_KEY` in `.env` (the Chat
   Assistant can also accept a key typed into its Settings panel). Keep this
   file private and never include your actual key in a shared install package.
3. If the Ollama server address differs from the original PC, update the
   service-specific URLs in `.env` (no Compose edit is needed):
   - `PDF_READER_LLM_URL` and `PIPER_LLM_URL`: native Ollama base URL, no `/v1`.
   - `CHAT_LLM_URL`, `DISTRIBUTOR_LLM_URL`, and `OLLAMA_BASE_URL`:
     OpenAI-compatible URL ending in `/v1`.
   - `OLLAMA_MCP_BASE_URL`: native Ollama base URL for the PDF2Audio MCP server,
     no `/v1`. The MCP server calls `/api/chat`, not `/v1/chat/completions`.
   PDF Reader's model is configured separately as `LLM_MODEL`.
4. Build and start the services:

   ```powershell
   docker compose up -d --build
   docker compose ps
   ```

5. On first startup, Piper attempts to download its default voice into
   `PDFcombo-ssl/data`. Check `docker compose logs piper-tts` if speech is
   unavailable. The first build and voice download can take time.

`docker compose ps` should show nine running services by default. The tenth
service, `pdf2audio-mcp-stdio`, uses a client transport instead of a network
port and is intentionally behind a profile:

```powershell
docker compose --profile mcp-stdio up -d
```

Do not start it unless a local MCP client will attach to it.

## Open the apps

| App | Address |
| --- | --- |
| Flash Generator | http://localhost:8535 |
| PDF Tutor quiz | https://localhost:8536 |
| PDF Reader | https://localhost:8501 |
| Chat Assistant | https://localhost:8520 |
| PDF2Audio podcast maker | http://localhost:8522 |
| PDF2Audio MCP (HTTP) | http://localhost:8523/mcp |
| PDF2Audio MCP (SSE) | http://localhost:8524/sse |
| MCP Client Distributor | http://localhost:7860 |
| Piper voice management | http://localhost:5000/ui |

The PDF Reader is a separate app from PDF Tutor: it uses
`Dockerfile.pdf-reader` and serves its own green GUI from
`PDFcombo-ssl/pdf_reader_app/`. It no longer uses Streamlit.

The Chat Assistant is also a separate non-Streamlit app. It uses
`Dockerfile.chat` and serves the green GUI from `PDFcombo-ssl/chat_app/`.
It supports both Ollama and OpenRouter: choose **Provider → OpenRouter**,
enter an API key (or set `OPENROUTER_API_KEY` in `.env`), then refresh the
model list. All previous controls — model, TTS, system prompt, voice, voice
mode, Speak Command, Stop Voice Mode, Clear Chat and hidden voice submission —
remain available.

PDF Reader, Chat Assistant, and PDF Tutor serve **HTTPS only** on 8501, 8520,
and 8536. Do not open those three with `http://`; use `https://`. From another
device on the LAN, the addresses are:

```text
https://192.168.1.19:8501
https://192.168.1.19:8520
https://192.168.1.19:8536
```

The images generate self-signed certificates containing `localhost`,
`127.0.0.1`, and `PUBLIC_IP` from `.env` (default `192.168.1.19`). If this PC
has a different LAN address, set `PUBLIC_IP` in `.env` before the first build
and rebuild with `docker compose up -d --build`. Export and trust the relevant
certificate in the browser/current-user root store for Chrome microphone
access:

On Windows, trust the exported certificate in the current-user root store:

```powershell
docker cp chat_assistant:/etc/ssl/certs/chat-assistant-cert.pem .\chat-assistant-cert.cer
Import-Certificate -FilePath .\chat-assistant-cert.cer -CertStoreLocation Cert:\CurrentUser\Root
```

On the Debian machine, export and trust the certificate system-wide:

```bash
docker cp chat_assistant:/etc/ssl/certs/chat-assistant-cert.pem ./chat-assistant-cert.crt
sudo cp chat-assistant-cert.crt /usr/local/share/ca-certificates/
sudo update-ca-certificates
```

If Chrome/Chromium on Linux still warns, add it to the user NSS store too:

```bash
sudo apt-get install -y libnss3-tools
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n pdf-tutor-chat -i ./chat-assistant-cert.crt
```

The PDF Reader and PDF Tutor certificates are at
`/etc/ssl/certs/piper-cert.pem` and
`/etc/ssl/certs/pdf-tutor-cert.pem` inside their containers. Repeat the export
and trust steps for each app you open by IP. Piper TTS supplies spoken replies;
it is separate from browser microphone recognition. Do not expose these
unauthenticated services to untrusted networks.

In Flash Generator's Cards panel, Ollama remains the default. Select
**OpenRouter** and a model to generate cards without Ollama. The status bar
shows whether OpenRouter accepted the configured key. OpenRouter receives
the selected document text and may charge for use; the displayed token
prices are estimates and other charges may apply. The legacy Tutor tab
continues to use Ollama.

Flashcard generation is strict and document-grounded. Both Ollama and
OpenRouter may use only the selected PDF text: no outside subject knowledge,
inferred causes, invented numbers, or related-but-unstated facts. Every kept
card must include a verbatim `source_excerpt` from the PDF that supports both
the question and answer. Cards that cannot be verified against the PDF are
discarded, so a request for 10 cards may return fewer when the selected text
does not support 10 grounded cards. When a 30-card request comes back short, the generator makes up to two
additional grounded passes for only the missing cards and rejects repeated
questions; it never fills the gap with invented facts.

OpenRouter generation uses a separate 600-second timeout and a 12,288-token
minimum output budget so slower models can finish a complete 30-card JSON deck
instead of being cut off. Both values can be raised in `.env` with
`OPENROUTER_TIMEOUT_SECONDS` and `FLASHCARD_MAX_TOKENS`.

## Load a quiz

Create or open a deck in Flash Generator and select **Approve and export
deck**. In the quiz, select **Load quiz flashcards**, then **Load quiz** beside
the deck. Decks are exchanged through `workspace/flashcard`, which the quiz
mounts read-only. The empty quiz screen remains visible before a deck is loaded.

Your new data stays on this PC in `workspace/flash-gen-data`,
`workspace/pdf-tutor-data`, `workspace/flashcard`, `workspace/pdf2audio-data`,
`workspace/mcp-distributor-data`, and `PDFcombo-ssl/data`.
Back up those folders separately when needed.

Browser speech recognition may send audio to the browser provider. WebRTC
server-side speech-to-text is not configured; Piper provides speech output,
not speech recognition.
