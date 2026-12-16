# PDF Audiobook Reader — install on another PC

This folder is a **self-contained install bundle for the PDF Reader only**.
It does not include or modify PDF Tutor, Flash Generator, or Chat Assistant.

The bundle contains its own Dockerfile, dependencies, GUI code, and the Piper
voice model, so it works without an internet connection at startup (Docker
still needs to be installed beforehand).

## Requirements

- Windows 10/11, macOS, or Linux
- Docker Desktop (or Docker Engine + Compose) installed and running
- Free ports **8501** (reader) and **5000** (Piper TTS)

## Install

1. Copy the whole `pdf-reader-install` folder to the other PC (USB drive,
   network share, etc.). Keep the folder structure intact.

2. Open a terminal in that folder.

3. Optional: copy `.env.example` to `.env` and edit the values if your Ollama
   server is not at the default address:

   ```powershell
   Copy-Item .env.example .env
   ```

   `LLM_BASE_URL` / `LLM_MODEL` are optional — the reader works without them;
   they are only used to answer unrecognized voice commands.

4. Build and start:

   ```powershell
   docker compose up -d --build
   docker compose ps
   ```

   First build can take several minutes while Python packages are installed.

5. Open the reader:

   ```
   https://localhost:8501
   ```

   The app uses HTTPS with a self-signed certificate (needed for browser
   microphone access). Accept the browser warning. Plain `http://` will not
   work.

## Using it

- Click **Add PDF** in the top bar to upload a PDF, or place PDF files in
  `PDFcombo-ssl/` and choose them under **On this device**.
- Use the left panel for page navigation and bookmarks/chapters.
- **Read this page** synthesizes speech with Piper and highlights each word.
- The **Voice** tab accepts commands like `next page`, `back`, `page 5`,
  `read page 3`, `chapter 1`, `read`, `speed 1.5`. Hands-free mode uses the
  browser microphone (HTTPS required).
- The **Settings** tab controls reading speed, Piper voice, and voice parameters.
- **OCR page** re-extracts a scanned page (Tesseract is included in the image).

## Useful commands

```powershell
docker compose logs -f pdf-reader      # reader logs
docker compose logs -f piper-tts       # speech service logs
docker compose restart pdf-reader      # restart only the reader
docker compose down                    # stop and remove both containers
```

## Notes

- Data is stored in memory in the reader; uploaded PDFs disappear when the
  container is recreated. Copy important PDFs into `PDFcombo-ssl/`.
- To move your settings/PDFs, copy the entire folder including `PDFcombo-ssl/`.
- Do not expose these services to untrusted networks — they have no authentication.
