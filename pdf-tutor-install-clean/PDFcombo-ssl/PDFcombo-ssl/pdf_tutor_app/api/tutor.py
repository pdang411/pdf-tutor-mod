import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..db import get_connection
from ..services.grading import check_answer
from ..services.tutor_service import answer_question
from ..services.voice_commands import is_next_command

router = APIRouter(prefix="/tutor", tags=["tutor"])


def _now():
    return datetime.now(timezone.utc).isoformat()


class ChatInput(BaseModel):
    document_id: str
    question: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    selected_text: str | None = Field(default=None, max_length=10000)


class GradeInput(BaseModel):
    answer: str = Field(min_length=1, max_length=4000)
    correct_answer: str = Field(min_length=1, max_length=4000)


class VoiceCommandInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/chat")
def tutor_chat(body: ChatInput, db=Depends(get_connection)):
    document = db.execute(
        "SELECT page_count FROM documents WHERE id = ?", (body.document_id,)
    ).fetchone()
    if document is None:
        raise HTTPException(404, "Document not found.")
    if body.page_start or body.page_end:
        start = body.page_start or 1
        end = body.page_end or start
        if start > end or end > document["page_count"]:
            raise HTTPException(422, "Page range is invalid.")
        page_query = db.execute(
            """SELECT page_number, extracted_text FROM document_pages
               WHERE document_id = ? AND page_number BETWEEN ? AND ?
               ORDER BY page_number""",
            (body.document_id, start, end),
        )
    else:
        page_query = db.execute(
            """SELECT page_number, extracted_text FROM document_pages
               WHERE document_id = ? ORDER BY page_number""",
            (body.document_id,),
        )
    pages = [(row["page_number"], row["extracted_text"]) for row in page_query]
    session_id = body.session_id
    timestamp = _now()
    if session_id:
        session = db.execute(
            "SELECT id FROM tutor_sessions WHERE id = ? AND document_id = ?",
            (session_id, body.document_id),
        ).fetchone()
        if session is None:
            raise HTTPException(404, "Tutor session not found for this document.")
    else:
        session_id = uuid.uuid4().hex
        db.execute(
            """INSERT INTO tutor_sessions
               (id, document_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)""",
            (session_id, body.document_id, body.question[:100], timestamp, timestamp),
        )
    answer, source_pages = answer_question(
        body.question, pages, selected_text=body.selected_text
    )
    db.executemany(
        """INSERT INTO tutor_messages
           (id, session_id, role, content, source_pages_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (uuid.uuid4().hex, session_id, "user", body.question, "[]", timestamp),
            (
                uuid.uuid4().hex, session_id, "assistant", answer,
                json.dumps(source_pages), _now(),
            ),
        ],
    )
    db.execute(
        "UPDATE tutor_sessions SET updated_at = ? WHERE id = ?", (_now(), session_id)
    )
    return {"session_id": session_id, "answer": answer, "source_pages": source_pages}


@router.post("/grade")
def grade_answer(body: GradeInput):
    return {"correct": check_answer(body.answer, body.correct_answer)}


@router.post("/voice-command")
def voice_command(body: VoiceCommandInput):
    return {"action": "next" if is_next_command(body.text) else "answer"}


@router.get("/sessions/{session_id}")
def tutor_session(session_id: str, db=Depends(get_connection)):
    session = db.execute(
        "SELECT * FROM tutor_sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if session is None:
        raise HTTPException(404, "Tutor session not found.")
    messages = db.execute(
        """SELECT role, content, source_pages_json, created_at FROM tutor_messages
           WHERE session_id = ? ORDER BY created_at""",
        (session_id,),
    ).fetchall()
    return {
        "session": dict(session),
        "messages": [
            {
                **dict(message),
                "source_pages": json.loads(message["source_pages_json"]),
            }
            for message in messages
        ],
    }
