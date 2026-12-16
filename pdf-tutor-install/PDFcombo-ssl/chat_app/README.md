# AI Assistant (port 8520)

Standalone, non-Streamlit chat GUI with the same green theme as PDF Tutor and
PDF Audiobook Reader. It is a separate app: it does not import or modify
`pdf_tutor_app`, `pdf_reader_app`, or `quiz_app`.

## Features

- Provider selector: **Ollama (local)** or **OpenRouter**
- Model selector with refresh; models are read from the provider's
  OpenAI-compatible `/models` endpoint
- OpenRouter key can come from `OPENROUTER_API_KEY` or be typed into Settings
  (sent only in the `X-OpenRouter-Key` header, never stored server-side)
- Streaming replies over Server-Sent Events
- TTS Enabled, System Prompt, Voice selector (Piper)
- Speak Command, continuous Enable Voice Mode, Stop Voice Mode
- Hidden voice form bridge preserved from the old Streamlit app
- Clear Chat and chat input/send

## Docker

`Dockerfile.chat` creates a self-signed HTTPS certificate in the image and
serves `https://localhost:8520`. The certificate covers `localhost` and
`127.0.0.1`. Export it with
`docker cp chat_assistant:/etc/ssl/certs/chat-assistant-cert.pem .\chat-assistant-cert.cer`
and trust it in the browser's certificate store before granting microphone
access. Other hosts need a trusted certificate with a matching SAN.

```
uvicorn chat_app.main:app --host 0.0.0.0 --port 8520 \
  --ssl-certfile /etc/ssl/certs/chat-assistant-cert.pem \
  --ssl-keyfile /etc/ssl/certs/chat-assistant-key.pem
```

`docker-compose.yml` points the `chat-assistant` service at this Dockerfile,
sets `TTS_BASE_URL`, `LLM_URL`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`,
`OLLAMA_MODEL`, and checks `/api/health` over HTTPS. No Streamlit command is
used. Chrome microphone input uses browser SpeechRecognition; Piper TTS only
produces audio output. Trust the generated certificate before granting
microphone access.

## API

| Route | Purpose |
| --- | --- |
| `GET /api/health` | service status |
| `GET /api/models?provider=ollama|openrouter` | model list |
| `GET /api/voices` | Piper voice list |
| `POST /api/synthesize` | text → WAV |
| `POST /api/chat` | streaming chat events |

OpenRouter receives messages when selected and may charge for usage.
