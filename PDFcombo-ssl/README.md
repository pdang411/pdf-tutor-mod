# Audio PDF Reader

PDF Audiobook Reader and Oral Quiz Assistant, powered by [Piper TTS](https://github.com/rhasspy/piper).

## Features

- **PDF Reader** (`app.py`): Upload or load PDFs from server, page-by-page with image preview
- **Text-to-Speech**: via self-hosted Piper TTS service
- **Page Navigation**: Next/prev, first/last, direct page input, chapter/bookmark navigation
- **Voice Commands**: Hands-free control via browser microphone (Web Speech API)
- **OCR Support**: Tesseract OCR for scanned/image PDFs
- **Speed Control**: Adjust reading speed 0.5x–2.0x
- **Sync Highlighting**: Word-by-word highlighting synchronized with audio playback
- **Audio Download**: Export pages as WAV files
- **PDF Tutor**: FastAPI study workspace for PDF reading, flashcards, document-grounded tutoring and Piper speech

## Quick Start

### Docker Compose (Recommended)

```bash
# Run from the pdf-tutor-mod parent folder, where docker-compose.yml is located
docker compose up --build
```

Services:
| Service | URL |
|---------|-----|
| PDF Reader | https://localhost:8501 |
| Flash Generator | http://localhost:8535 |
| PDF Quiz Tutor | https://localhost:8536 |
| Chat Assistant | https://localhost:8520 |
| PDF2Audio Podcast Maker | http://localhost:8522 |
| Piper TTS UI / API | http://localhost:5000 |

PDF Reader, Chat Assistant, and PDF2Audio are separate FastAPI apps with the
same green GUI theme. Chat Assistant and PDF2Audio support both Ollama and
OpenRouter with provider-specific model lists. PDF2Audio uses Piper for speech.
Set `OPENROUTER_API_KEY` in the Compose folder's private `.env` to enable
OpenRouter for PDF2Audio.
For numbered question-and-answer PDFs, PDF2Audio preserves the source question,
answer, explanation, "Why correct", reference, and formula text verbatim; the
selected model writes only the short introduction and closing.
The podcast subject can be overridden in the left panel. When left blank, the
introduction uses the printed first-page title if available, then infers the
subject from numbered question titles.

Chat Assistant, PDF Reader, and PDF Tutor serve HTTPS only for Chrome
microphone access. Their images create self-signed certificates containing
`localhost`, `127.0.0.1`, and `PUBLIC_IP` from `.env`. Set `PUBLIC_IP` before
the first build when accessing the apps by LAN IP. Do not use `http://` for
ports 8501, 8520, or 8536.

On Windows, trust the chat certificate with:

```powershell
docker cp chat_assistant:/etc/ssl/certs/chat-assistant-cert.pem .\chat-assistant-cert.cer
Import-Certificate -FilePath .\chat-assistant-cert.cer -CertStoreLocation Cert:\CurrentUser\Root
```

On Debian/Linux, trust it system-wide:

```bash
docker cp chat_assistant:/etc/ssl/certs/chat-assistant-cert.pem ./chat-assistant-cert.crt
sudo cp chat-assistant-cert.crt /usr/local/share/ca-certificates/
sudo update-ca-certificates
```

If Chrome/Chromium still warns, add it to the NSS store:

```bash
sudo apt-get install -y libnss3-tools
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n pdf-tutor-chat -i ./chat-assistant-cert.crt
```

Use the same steps for `piper-cert.pem` (PDF Reader) and
`pdf-tutor-cert.pem` (PDF Tutor) if you open those by IP.

`piper-tts` is reached by the other containers at `http://piper-tts:5000` on the Docker bridge network. The service is also published on `http://localhost:5000` so you can open the UI to download and test voices.

### Flash Generator and Quiz Tutor

The two services use separate SQLite databases. Flash Generator uses the
existing PDF extraction and card editor. Ollama is the default for flashcard
generation, with model `qwen3-coder:latest`. To use OpenRouter instead, set
`OPENROUTER_API_KEY` in the Compose folder's `.env`, rebuild the generator,
then choose OpenRouter and a model in the Cards panel. Refresh the model list
there when needed. The service status includes an authenticated OpenRouter key
check; it reports "not configured" when no key is set. OpenRouter receives
the selected document text and may charge for generation; displayed token
prices are estimates and other charges may apply. No automatic provider
fallback occurs. The legacy Tutor tab continues to use Ollama.
Keep `.env` private and do not copy it into a shared install package.
OCR is disabled by default. Select a deck, edit it and
click **Approve and export deck**. The resulting deck and hash manifest are
written to `workspace/flashcard/decks/<deck_id>`; PDFs, databases and keys
are not exported. The quiz mounts that folder read-only. Refresh the folder
in the quiz, import the deck, and start a quiz. Updating an imported deck
requires confirmation; existing quiz sessions keep their own card snapshots.
During a quiz, **Load quiz flashcards** opens the shared folder on the same
screen. Choose **Load quiz** beside a deck to start a new session using the
current answer policy. The previous session remains available to resume;
unsubmitted typed answers are not saved.
The quiz screen also appears before a deck is loaded; its study controls remain
disabled until a deck is selected. **Exit quiz** opens the library for saved
sessions, answer policy selection, and legacy PDF/XLSX imports.

The quiz supports typed answers, persistent sessions, reveal/hide controls,
deterministic grading, missed-card review and Piper playback. It does not call
Ollama. PDF/XLSX Q&A can also be imported directly into the quiz.
After submitting an answer, Piper reads the learner's response if correct, or
says "Please try again" if incorrect. Incorrect answers can be retried on the
same question; the score and missed-card review retain the first attempt.
Retries persist when a session is resumed.
The WebRTC transport receives audio at the quiz server, but its server-side
transcription adapter is disabled: no verified STT service is present. The
separate **Speak answer** button uses the browser's SpeechRecognition API
when available. It displays interim text and attempts to reconnect if the
browser stops listening. Select **Stop recording** to finalize speech, then
review and edit before submitting; **Cancel recording** clears the capture.
**Clear answer** clears a typed or recorded draft and cancels active capture so
you can record again.
The app imposes no recording time limit, but browser or service limits can
still interrupt or omit speech.
Browser recognition may send audio to the
browser provider; use typed answers if that is not acceptable. Browser
support and microphone permissions vary. Piper is only text-to-speech.
The generator's older Review and Tutor tabs remain available as legacy
features; the new quiz is at port 8536.

From the folder containing `docker-compose.yml`:

```powershell
# Only when ready to replace the old port-8535 tutor:
docker compose stop pdf-tutor
docker compose up -d --build flash-gen pdf-tutor
docker compose ps
docker compose logs flash-gen pdf-tutor
```

After changing the quiz interface, rebuild `pdf-tutor` to copy the updated
static files into its `pdf-tutor:local` image:

```powershell
docker compose up -d --build pdf-tutor
```

Port 8535 must be released by the old combined tutor before starting
`flash-gen`. The Compose service replacement may stop/recreate that old
container; back up its data first. The generator data directory is
`workspace/flash-gen-data`; quiz sessions are in `workspace/pdf-tutor-data`.
Set optional overrides by copying `.env.example` in the Compose folder to
`.env`. Ensure both containers can read the shared directory, while only
the generator needs write access.

The quiz also accepts approved `manifest.json` and `cards.json` decks placed
directly under `workspace/flashcard/<deck_id>`; unapproved manifests are
rejected. Generator exports retain their existing hashed
`workspace/flashcard/decks/<deck_id>/deck.json` format for compatibility.
The existing quiz database already contains session and answer tables; this
update reuses them without resetting the database or migrating the generator's
separate version-1 database. Previous sessions remain resumable.

The quiz image creates a self-signed certificate for `localhost`,
`127.0.0.1`, and `PUBLIC_IP`, like the other HTTPS apps. It is not automatically
trusted: the browser must trust that certificate before microphone use. For
another hostname or IP, set `PUBLIC_IP` and rebuild. Neither app provides
login; do not expose them to untrusted users.
The WebRTC test exercises a local Python-to-Python media connection, not a
Docker Desktop browser connection. The implementation uses host ICE
candidates with no STUN or TURN server; Docker NAT or firewalls can prevent
audio transport. Browser-to-container microphone connectivity and trusted
TLS still need to be verified in the target deployment.

#### Migration inventory

| Component | Status |
|---|---|
| PDF Reader and Piper | Existing service definitions preserved |
| Chat Assistant | Port 8520 retained; green FastAPI GUI with Ollama/OpenRouter |
| `pdf_tutor_app` PDF extraction, card generation, editing, Q&A and Piper helpers | Reused by the split applications |
| `flash_gen_app`, `static/`, `deck_exchange.py` | Generator and approved deck exchange |
| `quiz_app`, `quiz_app/static/` | Independent quiz, sessions and WebRTC |
| `Dockerfile.flash-gen`, `Dockerfile.pdf-tutor`, `requirements-quiz.txt` | Separate images and quiz dependencies |
| `backup_tutor_data.py`, `migrate_flash_gen.py` | Backup and generator data migration |
| Older review events and tutor-chat sessions | Retained in the migrated generator database; not imported into the new quiz |

#### Back up existing tutor data

Before migrating the existing tutor database or switching services, pause all
writes to `data` so the PDF files and database represent the same point in
time. From `PDFcombo-ssl`, create a backup in a **new** directory:

```powershell
python .\backup_tutor_data.py .\data ..\workspace\backups\pre-split
```

The script copies the data files and uses SQLite's online backup API to
capture the database, including committed WAL changes; it checks the backup
database for corruption. It refuses to overwrite an existing destination.
If the backup fails, the destination may contain an incomplete backup; choose
a new destination when retrying. Do not use a backup taken while files are
being changed as a guaranteed point-in-time snapshot.

To restore, stop all services that write to the data directory, retain the
current directory as a separate recovery copy, and copy the backup into a new
empty data directory. Verify its contents and database before configuring the
services to use it. Do not merge a backup into a live directory: old SQLite
WAL files can conflict with the restored database.

To prepare a generator data directory from that backup, use a new, empty
destination that does not already exist:

```powershell
python .\migrate_flash_gen.py ..\workspace\backups\pre-split ..\workspace\flash-gen-data
```

The migration copies the PDF library and snapshots the old SQLite database;
it does not modify the source. If migration fails, inspect the incomplete
destination and choose a new destination before retrying. Re-export any
desired decks from the generator and import them in the quiz.

Run the focused backend tests with:

```bash
py -m unittest discover -s tests -v
```

Before deploying, verify the model tag through the generator's `/api/health`;
check `docker compose ps` and `docker compose logs flash-gen pdf-tutor`.
Do not modify the existing Piper deployment to troubleshoot the tutor.

### Manual Installation (No Docker)

#### Ubuntu / Debian / Raspberry Pi OS

```bash
# Install system dependencies
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-venv ffmpeg tesseract-ocr espeak-ng libespeak-ng-dev libsndfile1

# Create a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install app packages
pip3 install -r requirements.txt

# Install Piper TTS server packages
pip3 install -r requirements.tts.txt

# Optional: install chat assistant packages
pip3 install -r requirements-chat.txt

# Start Piper TTS server (terminal 1)
python3 piper_ui.py

# Start PDF Reader (terminal 2)
streamlit run app.py --server.address=0.0.0.0 --server.port=8501
```

Manual install defaults to `http://localhost:5000`, so the PDF reader and chat assistant connect directly to the local Piper TTS server without extra environment variables.

#### Windows

1. Install [Python 3.11+](https://www.python.org/downloads/)
2. Install [ffmpeg](https://ffmpeg.org/download.html) (add to PATH)
3. Install [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) *(optional, for scanned PDFs)*
4. Run: `pip install -r requirements.txt`
5. Start Piper: `python piper_ui.py`
6. Start Streamlit: `streamlit run app.py`

## Usage

1. Open https://localhost:8501
2. Upload a PDF or select from server
3. Navigate pages with sidebar controls
4. Click **"Start Reading"** to generate audio
5. Download audio as WAV file

## Voice Commands

Try saying:

| Command | Action |
|---------|--------|
| `next` | Go to next page |
| `previous` | Go to previous page |
| `page 5` | Go to page 5 |
| `read page` | Generate audio for current page |
| `speed 1.5` | Set reading speed |

## Docker Architecture

The Compose stack runs nine services by default:

- **piper-tts** — internal TTS server on the Docker bridge network
- **pdf-reader** — standalone FastAPI PDF reader with green GUI on port 8501
- **flash-gen** — flashcard generator on port 8535
- **pdf-tutor** — quiz and study workspace on port 8536
- **chat-assistant** — standalone FastAPI chat UI with green GUI and OpenRouter support on port 8520
- **pdf2audio** — PDF podcast maker with Ollama/OpenRouter model selection and Piper audio on port 8522
- **pdf2audio-mcp-http** — PDF2Audio MCP server over streamable HTTP on port 8523
- **pdf2audio-mcp-sse** — PDF2Audio MCP server over SSE on port 8524
- **mcp-distributor** — Gradio routing UI for MCP tools on port 7860

`pdf2audio-mcp-stdio` is a client-transport helper, not a network daemon, so it is
behind the `mcp-stdio` profile. Start it only when needed with
`docker compose --profile mcp-stdio up -d`.

For Docker Compose, inter-service traffic stays on the bridge network. The app containers use the internal `piper-tts` hostname, while the TTS UI/API is also published to the host for voice setup and testing. The MCP distributor uses `PDF2AUDIO_MCP_FALLBACK_URL` for the SSE fallback; set `OLLAMA_MCP_BASE_URL` to the Ollama base URL without `/v1` because the MCP server calls the native `/api/chat` endpoint.

## Configuration

All settings are controlled via environment variables (see `docker-compose.yml`):

| Variable | Default | Description |
|----------|---------|-------------|
| `TTS_BASE_URL` | `http://localhost:5000` | Piper TTS server URL for standalone installs; Compose overrides this to `http://piper-tts:5000` |
| `MODEL` | `en_US-lessac-medium` | Default voice model |
| `DATA_DIR` | `/app/data` | Voice models directory |
| `LLM_BASE_URL` | `http://localhost:11434` | Ollama LLM URL (optional) |
| `LLM_MODEL` | `llama3` | Ollama model name |
| `TESSERACT_PATH` | *(system)* | Path to Tesseract binary (Windows) |
| `TTS_TIMEOUT_SECONDS` | `180` | Piper synthesis request timeout |
| `TTS_MAX_CHARS` | `2000` | Max characters per TTS request |
| `OPENROUTER_TIMEOUT_SECONDS` | `600` | OpenRouter request timeout for slow models |
| `FLASHCARD_MAX_TOKENS` | `12288` | Minimum output token budget for strict flashcard JSON |
| `PUBLIC_IP` | `192.168.1.19` | LAN IP included in self-signed HTTPS certificates |
| `PDF_RENDER_ZOOM` | `1.6` | PDF page render zoom factor |

## Piper TTS — Voice Model Setup

When Docker Compose is running, open **http://localhost:5000/ui** to download Piper voice models and test the voice output. The app containers still connect internally at `http://piper-tts:5000`.

The Piper server now honors the configured `MODEL` at startup when the matching `.onnx` file exists, so extra downloaded voices no longer override it. Long text is synthesized in a worker thread, and clients default to `TTS_MAX_CHARS=2000` with a `TTS_TIMEOUT_SECONDS=180` timeout to avoid slow-CPU timeouts.

For manual Raspberry Pi installs, the same UI stays available at **http://localhost:5000/ui** after `python3 piper_ui.py` starts.

## Troubleshooting

**"Internal Server Error"**
- Make sure Docker containers are running: `docker compose ps`
- Check Piper TTS is healthy: `curl http://localhost:5000/health`
- View logs: `docker compose logs -f`

**Slow on Raspberry Pi**
- Use a lighter voice model
- Enable OCR only when needed
- Use smaller PDFs first

**OCR not working**
- Linux: `sudo apt-get install tesseract-ocr`
- Windows: Download from https://github.com/UB-Mannheim/tesseract/wiki

## Project Structure

```
.
├── app.py              # Legacy Streamlit PDF Reader (not used by Compose)
├── chat_assistant.py   # Legacy Streamlit chat (not used by Compose)
├── chat_app/           # Standalone green chat GUI (FastAPI, port 8520)
├── mcp-client-distributor-chat/ # Gradio MCP routing UI (port 7860)
├── pdf2audio_app/      # Standalone green PDF podcast maker (FastAPI, port 8522)
├── services/pdf2audio/ # PDF2Audio MCP server (HTTP 8523, SSE 8524, stdio)
├── pdf_reader_app/     # Standalone green PDF reader (FastAPI, port 8501)
├── pdf_tutor.py        # Streamlit Oral Quiz Assistant
├── piper_ui.py         # FastAPI Piper TTS server
├── Dockerfile.chat     # Chat Assistant image
├── Dockerfile.pdf2audio # PDF2Audio podcast maker image
├── services/pdf2audio/Dockerfile.mcp # PDF2Audio MCP server image
├── Dockerfile.pdf-reader # PDF Reader image
├── Dockerfile.tts      # Piper TTS image
├── docker-compose.yml  # Full stack orchestration
├── requirements-pdf2audio.txt # PDF2Audio dependencies
├── requirements.txt    # PDF Reader dependencies
├── requirements.tts.txt# TTS server dependencies
├── data/               # Voice model files (.onnx) — gitignored
├── models/             # Extra model files — gitignored
└── templates/          # HTML templates
```
<img width="2514" height="1370" alt="Piper TTS set up 1" src="https://github.com/user-attachments/assets/eb1e39b6-5f9d-4be3-8e0d-4e16f7e763c4" />

<img width="2498" height="1376" alt="Piper TTS set up" src="https://github.com/user-attachments/assets/841eb869-897f-411b-a881-20a8be755dc7" />

## License

MIT
