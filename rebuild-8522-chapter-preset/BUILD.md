# Rebuild package — PDF2Audio (port 8522) Chapter Q&A Study preset

This folder contains the **complete app code** for the PDF2Audio Podcast Maker
with the new reusable **Chapter Q&A Study** format preset. It is ready for you
to copy into your project and rebuild.

## What is included

| File | Purpose |
|---|---|
| `PDFcombo-ssl/pdf2audio_app/services.py` | Parser + chapter preset rendering, model prompt handling, Piper dialogue parsing |
| `PDFcombo-ssl/pdf2audio_app/main.py` | `/api/draft` accepts the optional `podcast_title` field |
| `PDFcombo-ssl/pdf2audio_app/static/index.html` | Format dropdown option and podcast title input |
| `PDFcombo-ssl/pdf2audio_app/static/js/app.js` | Sends `podcast_title` to `/api/draft` |
| `PDFcombo-ssl/pdf2audio_app/config.py` | Unchanged (included for completeness) |
| `PDFcombo-ssl/pdf2audio_app/__init__.py` | Unchanged |
| `PDFcombo-ssl/pdf2audio_app/static/css/app.css` | Unchanged |
| `PDFcombo-ssl/tests/test_pdf2audio_services.py` | Tests for the preset and the study-guide PDF format |
| `PDFcombo-ssl/README.md` | Updated documentation |

## Apply

From this folder, copy `PDFcombo-ssl` over the same folder in your project root:

```powershell
Copy-Item .\PDFcombo-ssl\* ..\PDFcombo-ssl\ -Recurse -Force
```

(Adjust the destination if your project lives elsewhere.)

Then rebuild only the podcast service:

```powershell
docker compose up -d --build pdf2audio
```

## Verify

```powershell
Invoke-RestMethod http://127.0.0.1:8522/api/health
```

Open http://localhost:8522, choose **Chapter Q&A Study** in *Podcast format*,
optionally set *Chapter / subject override* and *Podcast title line*, upload your
chapter PDF, and generate a draft.

Run the tests locally before building if you like:

```powershell
cd PDFcombo-ssl
python -m pytest tests/test_pdf2audio_services.py -q
```

## Important notes

- **No example questions are hardcoded.** The questions/answers/explanations/
  references all come verbatim from the uploaded PDF. The only built-in defaults
  are format strings: preset name `Chapter Q&A Study`, podcast title fallback
  `STUDY PODCAST`, label `Two-Speaker Study Format`, and the spoken scaffolding
  ("Let's start with Question…", "Let's explain that…", "Why correct?", "Page
  Reference:").
- **OpenRouter settings were not changed.**
- Ollama remains the default provider using `qwen3-coder:latest` from your `.env`.
- The parser now recognizes the study-guide style `Answer - ... (Page Reference: X)`
  as well as `Answer: ... / Reference: ...`, which is what makes script
  generation fast: only a short intro/closing prompt is sent to the model
  instead of the whole PDF.

## Measured end-to-end (before packaging)

- Direct Ollama call: ~2.2 s
- 38-page / 216-question study guide PDF: ~3.7 s to generate the transcript
- Full test suite: 44 passed
