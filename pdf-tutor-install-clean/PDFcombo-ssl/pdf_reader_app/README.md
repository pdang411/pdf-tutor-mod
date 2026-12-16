# PDF Audiobook Reader (standalone app)

This is a **separate** application from `pdf-tutor`. It is **not** merged with
`pdf_tutor_app` / `quiz_app`, and it no longer uses Streamlit.

It reuses the original Python reader logic from `app.py` (PDF extraction,
Piper TTS, word-sync audio, voice commands, OCR) behind a FastAPI backend and a
green browser GUI styled to match the pdf-tutor theme (`#6ee7c1`).

## Files

| File | Purpose |
| --- | --- |
| `main.py` | FastAPI routes + static GUI hosting |
| `services.py` | Framework-free reader logic (PDF, TTS, OCR, commands) |
| `config.py` | Environment configuration |
| `static/index.html` | Green GUI markup |
| `static/css/app.css` | Green theme (same palette as pdf-tutor) |
| `static/js/app.js` | GUI behavior, PDF.js rendering, audio + voice commands |
| `static/vendor/pdfjs/` | Local PDF.js copy so this app stays independent |

## Run locally (from `PDFcombo-ssl`)

```powershell
python -m uvicorn pdf_reader_app.main:app --host 0.0.0.0 --port 8501
```

Open <http://localhost:8501>. For browser microphone access, run with HTTPS
using the certificate flags shown in `Dockerfile.pdf-reader`.

## Docker

The project `docker-compose.yml` now points the `pdf-reader` service at
`Dockerfile.pdf-reader` with `PDF_READER_LOCAL_DIR=/app`. The old Streamlit
`command:` was removed — the new image starts uvicorn and generates its own
HTTPS certificates at `/etc/ssl/certs/piper-{cert,key}.pem`.

All other services (piper-tts, flash-gen, pdf-tutor, chat-assistant) are
unchanged and remain separate apps.

After rebuilding the `pdf-reader` image, the green GUI is served on the same
port and HTTPS address as before: <https://localhost:8501>.

## Environment variables

Same as the old reader, plus:

- `APP_HOST`, `APP_PORT` — local bind address
- `PDF_READER_LOCAL_DIR` — folder scanned by “On this device”
- `PDF_READER_SSL_CERT`, `PDF_READER_SSL_KEY` — optional HTTPS files
- `MAX_UPLOAD_MB` — upload limit (default 500)
