import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from ..config import get_settings
from ..db import get_connection
from ..services.qa_parser import extract_questions_from_excel, extract_questions_from_pdf

router = APIRouter(prefix="/legacy", tags=["legacy imports"])


@router.post("/qa")
async def import_qa(file: UploadFile = File(...), enable_ocr: bool = False,
                    db=Depends(get_connection)):
    settings = get_settings()
    extension = Path(file.filename or "").suffix.lower()
    if extension not in {".pdf", ".xlsx"}:
        raise HTTPException(415, "Legacy Q&A import supports PDF and XLSX files.")
    content = await file.read(settings.max_upload_bytes + 1)
    await file.close()
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, "Upload exceeds the configured size limit.")
    if extension == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise HTTPException(415, "The uploaded file does not have a PDF signature.")
        if enable_ocr and not settings.ocr_enabled:
            raise HTTPException(409, "OCR is disabled. Set OCR_ENABLED=true to enable it.")
        try:
            pairs = extract_questions_from_pdf(content, enable_ocr=enable_ocr)
        except Exception as error:
            raise HTTPException(422, f"Could not parse PDF questions: {error}") from error
    else:
        try:
            pairs = extract_questions_from_excel(content)
        except Exception as error:
            raise HTTPException(422, f"Could not read the XLSX workbook: {error}") from error
    if not pairs:
        raise HTTPException(422, "No question-and-answer pairs were found.")

    timestamp = datetime.now(timezone.utc).isoformat()
    deck_id = uuid.uuid4().hex
    title = Path(file.filename or "Imported Q&A").stem[:200]
    db.execute(
        """INSERT INTO decks(id, title, source_scope, created_at, updated_at)
           VALUES (?, ?, 'legacy-import', ?, ?)""",
        (deck_id, title, timestamp, timestamp),
    )
    db.executemany(
        """INSERT INTO cards
           (id, deck_id, front, back, source_excerpt, position, created_at, updated_at)
           VALUES (?, ?, ?, ?, '', ?, ?, ?)""",
        [
            (uuid.uuid4().hex, deck_id, question, answer, index, timestamp, timestamp)
            for index, (question, answer) in enumerate(pairs)
        ],
    )
    return {"deck_id": deck_id, "title": title, "imported_cards": len(pairs)}
