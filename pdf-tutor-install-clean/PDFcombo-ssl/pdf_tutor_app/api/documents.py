import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from ..config import get_settings
from ..db import get_connection
from ..services.pdf_service import (
    EXTRACTION_VERSION,
    extract_ocr_page,
    inspect_pdf,
    page_text_hash,
)

router = APIRouter(prefix="/documents", tags=["documents"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _document_response(row):
    result = dict(row)
    result["toc"] = json.loads(result.pop("toc_json"))
    result.pop("stored_path", None)
    return result


@router.post("")
async def upload_document(
    file: UploadFile = File(...), db=Depends(get_connection)
):
    settings = get_settings()
    name = Path(file.filename or "upload.pdf").name
    if Path(name).suffix.lower() != ".pdf":
        raise HTTPException(415, "Only PDF uploads are supported.")
    library = settings.data_dir / "library"
    library.mkdir(parents=True, exist_ok=True)
    document_id = uuid.uuid4().hex
    document_dir = library / document_id
    document_dir.mkdir()
    temp_path = document_dir / "upload.tmp"
    digest = hashlib.sha256()
    size = 0
    signature = b""
    try:
        with temp_path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise HTTPException(
                        413,
                        f"Upload exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB limit.",
                    )
                if len(signature) < 5:
                    signature += chunk[: 5 - len(signature)]
                digest.update(chunk)
                target.write(chunk)
        if signature != b"%PDF-":
            raise HTTPException(415, "The uploaded file does not have a PDF signature.")
        file_hash = digest.hexdigest()
        existing = db.execute(
            "SELECT * FROM documents WHERE sha256 = ?", (file_hash,)
        ).fetchone()
        if existing:
            shutil.rmtree(document_dir)
            return _document_response(existing)

        page_count, toc, pages = inspect_pdf(temp_path)
        stored_path = document_dir / "original.pdf"
        os.replace(temp_path, stored_path)
        timestamp = _now()
        db.execute(
            """INSERT INTO documents
               (id, original_name, stored_path, sha256, file_size, page_count,
                toc_json, extracted_at, created_at, extraction_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                document_id, name, str(stored_path), file_hash, size, page_count,
                json.dumps(toc), timestamp, timestamp, EXTRACTION_VERSION,
            ),
        )
        db.executemany(
            """INSERT INTO document_pages
               (document_id, page_number, extracted_text, extraction_method, text_hash)
               VALUES (?, ?, ?, ?, ?)""",
            [
                (document_id, number, text, method, page_text_hash(text))
                for number, text, method in pages
            ],
        )
        return _document_response(
            db.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        )
    except Exception:
        if document_dir.exists():
            shutil.rmtree(document_dir)
        raise
    finally:
        await file.close()


@router.get("")
def list_documents(db=Depends(get_connection)):
    rows = db.execute(
        """SELECT id, original_name, file_size, page_count, created_at, toc_json
           FROM documents ORDER BY created_at DESC"""
    ).fetchall()
    return [_document_response(row) for row in rows]


@router.get("/{document_id}")
def get_document(document_id: str, db=Depends(get_connection)):
    row = db.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found.")
    return _document_response(row)


@router.get("/{document_id}/pages/{page_number}")
def get_page(document_id: str, page_number: int, db=Depends(get_connection)):
    row = db.execute(
        """SELECT page_number, extracted_text, extraction_method
           FROM document_pages WHERE document_id = ? AND page_number = ?""",
        (document_id, page_number),
    ).fetchone()
    if row is None:
        exists = db.execute(
            "SELECT 1 FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if not exists:
            raise HTTPException(404, "Document not found.")
        raise HTTPException(404, "Page number is outside this document.")
    return dict(row)


@router.get("/{document_id}/file")
def get_document_file(document_id: str, range_header: str | None = Header(default=None, alias="Range"),
                      db=Depends(get_connection)):
    row = db.execute(
        "SELECT stored_path, file_size FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found.")
    path = Path(row["stored_path"])
    size = row["file_size"]
    start, end, status = 0, size - 1, 200
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(size)}
    if range_header:
        try:
            if not range_header.startswith("bytes=") or "," in range_header:
                raise ValueError
            range_start, range_end = range_header[6:].split("-", 1)
            if range_start:
                start = int(range_start)
                end = min(int(range_end), size - 1) if range_end else size - 1
            else:
                suffix = int(range_end)
                start = max(size - suffix, 0)
                end = size - 1
                if suffix <= 0:
                    raise ValueError
            if start < 0 or start >= size or end < start:
                raise ValueError
        except ValueError as error:
            raise HTTPException(416, "Invalid byte range.") from error
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)

    def stream():
        with path.open("rb") as source:
            source.seek(start)
            remaining = end - start + 1
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        stream(), status_code=status, media_type="application/pdf", headers=headers
    )


@router.post("/{document_id}/extract")
def extract_page(document_id: str, page: int, db=Depends(get_connection)):
    row = db.execute(
        "SELECT stored_path FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found.")
    current = db.execute(
        "SELECT * FROM document_pages WHERE document_id = ? AND page_number = ?",
        (document_id, page),
    ).fetchone()
    if current is None:
        raise HTTPException(404, "Page number is outside this document.")
    if current["extracted_text"].strip():
        return dict(current)
    text = extract_ocr_page(Path(row["stored_path"]), page)
    db.execute(
        """UPDATE document_pages SET extracted_text = ?, extraction_method = ?,
           text_hash = ? WHERE document_id = ? AND page_number = ?""",
        (text, "tesseract", page_text_hash(text), document_id, page),
    )
    return {
        "page_number": page,
        "extracted_text": text,
        "extraction_method": "tesseract",
    }


@router.delete("/{document_id}")
def delete_document(document_id: str, delete_decks: bool = False,
                    db=Depends(get_connection)):
    row = db.execute(
        "SELECT stored_path FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found.")
    decks = db.execute(
        "SELECT id FROM decks WHERE document_id = ?", (document_id,)
    ).fetchall()
    if decks and not delete_decks:
        raise HTTPException(
            409,
            "This document has saved decks. Confirm delete_decks=true to remove them; "
            "otherwise keep the document.",
        )
    if delete_decks:
        db.executemany("DELETE FROM decks WHERE id = ?", [(deck["id"],) for deck in decks])
    stored_path = Path(row["stored_path"])
    db.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    db.commit()
    shutil.rmtree(stored_path.parent, ignore_errors=False)
    return {"deleted": True}
