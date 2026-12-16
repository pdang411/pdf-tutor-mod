# AI Assistant — install on another PC

This folder is a **self-contained install bundle for the Chat Assistant only**
(port 8520). It does not include or modify PDF Tutor, PDF Reader or Flash
Generator. It serves its own green GUI from `PDFcombo-ssl/chat_app/` and is
not Streamlit.

The bundle contains its own Dockerfile, dependencies, GUI code, and the Piper
voice model, so it works without an internet connection at startup (Docker
still needs to be installed beforehand).

## Requirements

- Windows 10/11, macOS, or Linux
- Docker Desktop (or Docker Engine + Compose) installed and running
- Free ports **8520** (assistant) and **5000** (Piper TTS)

## Install

1. Copy the whole `chat-assistant-install` folder to the other PC (USB drive,
   network share, etc.). Keep the folder structure intact.

2. Open a terminal in that folder.

3. Optional: copy `.env.example` to `.env`:

   ```powershell
   Copy-Item .env.example .env
   ```

   Set `LLM_URL` to your Ollama OpenAI-compatible endpoint (must end in `/v1`).
   To use OpenRouter, either set `OPENROUTER_API_KEY` here or enter the key in
   the assistant's **Settings → OpenRouter API key** field after opening it.
   Keep `.env` private — never share your real API key.

4. Build and start:

   ```powershell
   docker compose up -d --build
   docker compose ps
   ```

   First build can take several minutes while Python packages are installed.

5. Open the assistant:

   ```
   https://localhost:8520
   ```

The app's image creates a self-signed certificate for `localhost` and
`127.0.0.1`. Export it and trust it in the current-user root store to enable
Chrome microphone access:

```powershell
docker cp chat_assistant:/etc/ssl/certs/chat-assistant-cert.pem .\chat-assistant-cert.cer
Import-Certificate -FilePath .\chat-assistant-cert.cer -CertStoreLocation Cert:\CurrentUser\Root
```

Restart Chrome and grant microphone permission. The default certificate covers
`localhost` and `127.0.0.1` only; use a trusted certificate with a matching SAN
for another hostname or IP. Piper TTS provides spoken replies, while
microphone recognition is handled by the browser.

## Using it

- Choose **Ollama (local)** or **OpenRouter** as the provider, then select a
  model. Click the ↻ button to refresh the model list after changing provider
  or entering a key.
- **TTS Enabled**, **System Prompt**, and **Voice** behave like the old app.
- **Speak Command** listens once and submits through the hidden voice form.
- **Enable Voice Mode** listens continuously and auto-submits after a short
  pause. **Stop Voice Mode** ends continuous listening.
- **Clear Chat** clears the visible conversation.
- Browser speech recognition requires HTTPS and microphone permission in
  Chromium browsers.

## Useful commands

```powershell
docker compose logs -f chat-assistant   # assistant logs
docker compose logs -f piper-tts        # speech service logs
docker compose restart chat-assistant    # restart only the assistant
docker compose down                      # stop and remove both containers
```

## Notes

- Chat history is kept in the browser only; clearing browser data removes it.
- OpenRouter receives your messages and may charge for use.
- Do not expose these unauthenticated services to untrusted networks.
