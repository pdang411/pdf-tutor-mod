"""Configuration for the standalone PDF Audiobook Reader.

All values are environment-driven so the app can run locally or in a container
without code changes. Defaults match the previous Streamlit reader.
"""

import os
from pathlib import Path

# Piper TTS service
TTS_BASE_URL = os.getenv("TTS_BASE_URL", "http://localhost:5000")
TTS_TIMEOUT = int(os.getenv("TTS_TIMEOUT_SECONDS", "180"))
TTS_MAX_CHARS = int(os.getenv("TTS_MAX_CHARS", "2000"))

# Optional Ollama LLM used only for unknown voice commands
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://192.168.1.16:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "llama3")
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT_SECONDS", "60"))

# PDF rendering
PDF_RENDER_ZOOM = float(os.getenv("PDF_RENDER_ZOOM", "1.6"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "500"))

# OCR
TESSERACT_PATH = os.getenv("TESSERACT_PATH", "")

# Directory scanned by "Load PDF from server"
LOCAL_PDF_DIR = Path(os.getenv("PDF_READER_LOCAL_DIR", os.getcwd()))

# Server bind settings (used by ``python -m pdf_reader_app``)
APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = int(os.getenv("APP_PORT", "8501"))
SSL_CERT = os.getenv("PDF_READER_SSL_CERT", "")
SSL_KEY = os.getenv("PDF_READER_SSL_KEY", "")
