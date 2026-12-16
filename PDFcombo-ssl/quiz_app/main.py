import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from deck_exchange import Deck, DeckCard, DeckSource, load_approved_deck, load_deck
from pdf_tutor_app.api.voice import router as voice_router
from pdf_tutor_app.services.grading import check_answer
from pdf_tutor_app.services.qa_parser import extract_questions_from_excel, extract_questions_from_pdf
from pdf_tutor_app.services.voice_commands import is_next_command
from quiz_app.db import connection, initialize


def shared_dir():
    return Path(os.getenv("SHARED_FLASHCARD_DIR", "/workspace/flashcard"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    yield
    from quiz_app.webrtc import close_all
    await close_all()


app = FastAPI(title="PDF Quiz Tutor", lifespan=lifespan)


@app.middleware("http")
async def disable_static_cache(request, call_next):
    response = await call_next(request)
    if request.url.path in {"/", "/index.html", "/app.js", "/style.css", "/speech_input.js"}:
        response.headers["Cache-Control"] = "no-cache"
    return response


app.include_router(voice_router, prefix="/api")
from quiz_app.webrtc import router as webrtc_router
app.include_router(webrtc_router, prefix="/api")


@app.get("/api/health")
def health():
    return {"status": "ok", "stt": "disabled"}


@app.get("/api/available-decks")
def available_decks():
    directory = shared_dir() / "decks"
    if not shared_dir().exists():
        return []
    if shared_dir().is_symlink() or directory.is_symlink():
        raise HTTPException(400, "Deck folder cannot be a symbolic link.")
    results = []
    paths = [(path, load_deck) for path in sorted(directory.iterdir())] if directory.exists() else []
    paths += [(path, load_approved_deck) for path in sorted(shared_dir().iterdir())
              if path.name not in {"decks", "incoming", "archive", ".tmp"}]
    seen = set()
    for path, loader in paths:
        if path.is_symlink() or not path.is_dir():
            continue
        if path.name in seen:
            results.append({"id": path.name, "error": "Duplicate deck ID in shared folder."})
            continue
        seen.add(path.name)
        try:
            deck, digest = loader(shared_dir(), path.name)
            results.append({"id": deck.deck_id, "title": deck.title, "card_count": len(deck.cards),
                            "source": deck.source.document_name, "updated_at": deck.updated_at, "sha256": digest})
        except (ValueError, ValidationError, OSError) as error:
            results.append({"id": path.name, "error": str(error)})
    return results


@app.post("/api/import/{deck_id}")
def import_deck(deck_id: str, confirm_update: bool = False, db=Depends(connection)):
    try:
        legacy = shared_dir() / "decks" / deck_id
        approved = shared_dir() / deck_id
        if legacy.exists() and approved.exists():
            raise ValueError("Duplicate deck ID in shared folder.")
        deck, digest = (load_deck(shared_dir(), deck_id) if legacy.exists()
                        else load_approved_deck(shared_dir(), deck_id))
    except (ValueError, ValidationError, OSError) as error:
        raise HTTPException(422, f"Invalid deck: {error}") from error
    old = db.execute("SELECT digest FROM decks WHERE id=?", (deck_id,)).fetchone()
    if old and old["digest"] != digest and not confirm_update:
        raise HTTPException(409, "Deck has changed; confirm the update to import it.")
    db.execute(
        """INSERT INTO decks(id,title,digest,data) VALUES(?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET title=excluded.title,digest=excluded.digest,data=excluded.data""",
        (deck_id, deck.title, digest, deck.model_dump_json()),
    )
    db.commit()
    return {"id": deck_id, "updated": bool(old and old["digest"] != digest)}


@app.get("/api/decks")
@app.get("/api/quiz/decks")
def decks(db=Depends(connection)):
    return [dict(row) for row in db.execute("SELECT id,title FROM decks ORDER BY title")]


@app.delete("/api/decks/{deck_id}")
def delete_deck(deck_id: str, db=Depends(connection)):
    """Remove an imported deck. Saved quiz sessions keep their own card snapshots."""
    cursor = db.execute("DELETE FROM decks WHERE id=?", (deck_id,))
    if cursor.rowcount == 0:
        raise HTTPException(404, "Imported deck not found.")
    db.commit()
    return {"deleted": True, "deck_id": deck_id}


def _deck_data(db, deck_id: str):
    row = db.execute("SELECT * FROM decks WHERE id=?", (deck_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Imported deck not found.")
    return row, json.loads(row["data"])


def _save_deck_data(db, deck_id: str, data: dict):
    db.execute(
        "UPDATE decks SET data=?, digest='local-edit' WHERE id=?",
        (json.dumps(data), deck_id),
    )


@app.get("/api/decks/{deck_id}/cards")
def deck_cards(deck_id: str, db=Depends(connection)):
    """Cards in an imported deck, ordered for management."""
    _, data = _deck_data(db, deck_id)
    cards = sorted(data.get("cards", []), key=lambda card: card.get("position", 0))
    return [{
        "card_id": card.get("card_id"), "position": card.get("position", index),
        "front": card.get("front", ""), "back": card.get("back", ""),
        "source_page_start": card.get("source_page_start"),
        "source_page_end": card.get("source_page_end"),
    } for index, card in enumerate(cards)]


@app.delete("/api/decks/{deck_id}/cards/{card_id}")
def delete_card(deck_id: str, card_id: str, db=Depends(connection)):
    """Delete one chosen flashcard from an imported deck."""
    _, data = _deck_data(db, deck_id)
    cards = data.get("cards", [])
    remaining = [card for card in cards if card.get("card_id") != card_id]
    if len(remaining) == len(cards):
        raise HTTPException(404, "Card not found in this deck.")
    for index, card in enumerate(remaining):
        card["position"] = index
    data["cards"] = remaining
    _save_deck_data(db, deck_id, data)
    db.commit()
    return {"deleted": True, "remaining": len(remaining)}


class MoveCard(BaseModel):
    direction: Literal["up", "down"] = "up"


@app.post("/api/decks/{deck_id}/cards/{card_id}/move")
def move_card(deck_id: str, card_id: str, body: MoveCard, db=Depends(connection)):
    """Reorder a flashcard inside an imported deck."""
    _, data = _deck_data(db, deck_id)
    cards = sorted(data.get("cards", []), key=lambda card: card.get("position", 0))
    index = next((i for i, card in enumerate(cards) if card.get("card_id") == card_id), None)
    if index is None:
        raise HTTPException(404, "Card not found in this deck.")
    target = index - 1 if body.direction == "up" else index + 1
    if target < 0 or target >= len(cards):
        raise HTTPException(409, "Card is already at that end of the deck.")
    cards[index], cards[target] = cards[target], cards[index]
    for position, card in enumerate(cards):
        card["position"] = position
    data["cards"] = cards
    _save_deck_data(db, deck_id, data)
    db.commit()
    return {"moved": True}


@app.post("/api/legacy")
async def legacy(file: UploadFile = File(...), db=Depends(connection)):
    filename = Path(file.filename or "").name
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".xlsx"}:
        raise HTTPException(415, "Only PDF and XLSX Q&A files are supported.")
    content = await file.read(25 * 1024 * 1024 + 1)
    await file.close()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(413, "File exceeds the 25 MB limit.")
    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(415, "Invalid PDF signature.")
    try:
        pairs = extract_questions_from_pdf(content, enable_ocr=False) if extension == ".pdf" else extract_questions_from_excel(content)
        if not pairs:
            raise HTTPException(422, "No question-and-answer pairs were found.")
        timestamp = datetime.now(timezone.utc).isoformat()
        deck_id = uuid.uuid4().hex
        deck = Deck(schema_version=1, deck_id=deck_id, title=Path(filename).stem[:200] or "Imported Q&A",
                    created_at=timestamp, updated_at=timestamp,
                    source=DeckSource(document_name=filename[:500], scope="legacy-import"),
                    cards=[DeckCard(card_id=uuid.uuid4().hex, position=i, front=q, back=a)
                           for i, (q, a) in enumerate(pairs)])
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(422, "Unable to parse the Q&A file.") from error
    db.execute("INSERT INTO decks(id,title,digest,data) VALUES(?,?,?,?)", (deck_id, deck.title, "legacy", deck.model_dump_json()))
    db.commit()
    return {"id": deck_id, "card_count": len(deck.cards)}


class StartQuiz(BaseModel):
    deck_id: str
    policy: Literal["exam", "manual", "after_grading", "always"] = "exam"
    missed_session_id: str | None = None


@app.post("/api/sessions")
def start_quiz(body: StartQuiz, db=Depends(connection)):
    row = db.execute("SELECT * FROM decks WHERE id=?", (body.deck_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Import a deck first.")
    cards = json.loads(row["data"])["cards"]
    if body.missed_session_id:
        previous = db.execute("SELECT * FROM sessions WHERE id=? AND deck_id=?", (body.missed_session_id, body.deck_id)).fetchone()
        if not previous:
            raise HTTPException(404, "Previous session not found.")
        old_cards = json.loads(previous["cards"])
        missed = {r["card_index"] for r in db.execute("SELECT card_index FROM answers WHERE session_id=? AND correct=0", (body.missed_session_id,))}
        cards = [card for i, card in enumerate(old_cards) if i in missed]
    if not cards:
        raise HTTPException(422, "There are no cards to quiz.")
    session_id = uuid.uuid4().hex
    db.execute("INSERT INTO sessions(id,deck_id,title,cards,policy,created_at) VALUES(?,?,?,?,?,?)",
               (session_id, body.deck_id, row["title"], json.dumps(cards), body.policy, datetime.now(timezone.utc).isoformat()))
    db.commit()
    return {"id": session_id}


def state(db, session_id):
    session = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    if not session:
        raise HTTPException(404, "Quiz session not found.")
    cards = json.loads(session["cards"])
    answers = db.execute("SELECT * FROM answers WHERE session_id=? ORDER BY card_index", (session_id,)).fetchall()
    current = next((a for a in answers if a["card_index"] == session["current_index"]), None)
    result = {"id": session_id, "deck_id": session["deck_id"], "title": session["title"],
              "index": session["current_index"], "total": len(cards), "finished": bool(session["finished"]),
              "panel_visible": bool(session["panel_visible"]), "policy": session["policy"],
              "score": sum(a["correct"] for a in answers), "answered": len(answers),
              "missed": sum(not a["correct"] for a in answers),
              "skipped": sum(a["skipped"] for a in answers)}
    if not session["finished"]:
        card = cards[session["current_index"]]
        result["question"] = card["front"]
        result["card_id"] = card["card_id"]
        result["source_page_start"] = card["source_page_start"]
        result["source_page_end"] = card["source_page_end"]
        if session["revealed"] == 1 or (session["revealed"] != -1 and
                (session["policy"] == "always" or (session["policy"] == "after_grading" and current))):
            result["answer"] = card["back"]
            result["explanation"] = card["explanation"]
        if current:
            result["feedback"] = {"response": current["response"], "correct": bool(current["correct"]), "skipped": bool(current["skipped"])}
            retry = db.execute("SELECT response,correct FROM answer_retries WHERE session_id=? AND card_index=?",
                               (session_id, session["current_index"])).fetchone()
            if retry:
                result["retry_feedback"] = {"response": retry["response"], "correct": bool(retry["correct"])}
    return result


@app.get("/api/sessions")
def list_sessions(db=Depends(connection)):
    return [dict(row) for row in db.execute("SELECT id,deck_id,title,created_at,finished FROM sessions ORDER BY created_at DESC LIMIT 100")]


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str, db=Depends(connection)):
    return state(db, session_id)


class Answer(BaseModel):
    response: str = Field(min_length=1, max_length=4000)
    elapsed_ms: int | None = Field(default=None, ge=0)
    card_id: str | None = None


@app.post("/api/sessions/{session_id}/answer")
def answer(session_id: str, body: Answer, db=Depends(connection)):
    db.execute("BEGIN IMMEDIATE")
    current = state(db, session_id)
    if current["finished"]:
        raise HTTPException(409, "Quiz is finished.")
    if not body.response.strip():
        raise HTTPException(422, "Answer cannot be blank.")
    if "feedback" in current:
        raise HTTPException(409, "This question was already answered.")
    row = db.execute("SELECT cards,current_index FROM sessions WHERE id=?", (session_id,)).fetchone()
    card = json.loads(row["cards"])[row["current_index"]]
    if body.card_id is not None and body.card_id != card["card_id"]:
        raise HTTPException(409, "The question has changed; reload the session.")
    correct = check_answer(body.response, card["back"])
    db.execute("INSERT INTO answers VALUES(?,?,?,?,?,?)", (session_id, row["current_index"], body.response, int(correct), 0, body.elapsed_ms))
    result = state(db, session_id)
    db.commit()
    return result


@app.post("/api/sessions/{session_id}/retry")
def retry_answer(session_id: str, body: Answer, db=Depends(connection)):
    db.execute("BEGIN IMMEDIATE")
    current = state(db, session_id)
    if current["finished"]:
        raise HTTPException(409, "Quiz is finished.")
    if not body.response.strip():
        raise HTTPException(422, "Answer cannot be blank.")
    if body.card_id is not None and body.card_id != current["card_id"]:
        raise HTTPException(409, "The question has changed; reload the session.")
    feedback = current.get("feedback")
    if not feedback or feedback["correct"] or feedback["skipped"] or current.get("retry_feedback", {}).get("correct"):
        raise HTTPException(409, "This question cannot be retried.")
    row = db.execute("SELECT cards,current_index FROM sessions WHERE id=?", (session_id,)).fetchone()
    card = json.loads(row["cards"])[row["current_index"]]
    correct = check_answer(body.response, card["back"])
    db.execute("""INSERT INTO answer_retries(session_id,card_index,response,correct) VALUES(?,?,?,?)
                  ON CONFLICT(session_id,card_index) DO UPDATE SET response=excluded.response,correct=excluded.correct""",
               (session_id, row["current_index"], body.response, int(correct)))
    result = state(db, session_id)
    db.commit()
    return result


class Action(BaseModel):
    action: Literal["next", "skip", "reveal", "hide_answer", "toggle_card", "finish"]
    card_id: str | None = None


@app.post("/api/sessions/{session_id}/action")
def action(session_id: str, body: Action, db=Depends(connection)):
    db.execute("BEGIN IMMEDIATE")
    current = state(db, session_id)
    if current["finished"]:
        raise HTTPException(409, "Quiz is finished.")
    if body.card_id is not None and body.card_id != current["card_id"]:
        raise HTTPException(409, "The question has changed; reload the session.")
    index = current["index"]
    if body.action in ("next", "skip"):
        if "feedback" not in current:
            db.execute("INSERT INTO answers VALUES(?,?,?,?,?,?)", (session_id, index, "", 0, 1, None))
        if index + 1 >= current["total"]:
            db.execute("UPDATE sessions SET finished=1 WHERE id=?", (session_id,))
        else:
            db.execute("UPDATE sessions SET current_index=current_index+1,revealed=0 WHERE id=?", (session_id,))
    elif body.action == "toggle_card":
        db.execute("UPDATE sessions SET panel_visible=1-panel_visible WHERE id=?", (session_id,))
    elif body.action == "reveal":
        if current["policy"] == "after_grading" and "feedback" not in current:
            raise HTTPException(409, "This policy permits reveal only after grading.")
        db.execute("UPDATE sessions SET revealed=1 WHERE id=?", (session_id,))
    elif body.action == "hide_answer":
        db.execute("UPDATE sessions SET revealed=-1 WHERE id=?", (session_id,))
    else:
        db.execute("UPDATE sessions SET finished=1 WHERE id=?", (session_id,))
    result = state(db, session_id)
    db.commit()
    return result


class CommandInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@app.post("/api/tutor/voice-command")
def voice_command(body: CommandInput):
    return {"action": "next" if is_next_command(body.text) else "answer"}


class GradeInput(BaseModel):
    answer: str = Field(min_length=1, max_length=4000)
    correct_answer: str = Field(min_length=1, max_length=4000)


@app.post("/api/tutor/grade")
def grade_answer(body: GradeInput):
    return {"correct": check_answer(body.answer, body.correct_answer)}


class QuizStart(BaseModel):
    deck_id: str
    answer_policy: Literal["hidden", "manual", "after_grading", "always"] = "hidden"


@app.post("/api/quiz/sessions")
def quiz_start(body: QuizStart, db=Depends(connection)):
    result = start_quiz(StartQuiz(deck_id=body.deck_id, policy="exam" if body.answer_policy == "hidden" else body.answer_policy), db)
    return {"session_id": result["id"], **state(db, result["id"])}


@app.get("/api/quiz/sessions/{session_id}")
def quiz_session(session_id: str, db=Depends(connection)):
    return state(db, session_id)


class QuizAnswer(BaseModel):
    card_id: str = Field(min_length=1, max_length=100)
    answer: str = Field(min_length=1, max_length=4000)
    elapsed_ms: int | None = Field(default=None, ge=0)


@app.post("/api/quiz/sessions/{session_id}/answer")
def quiz_answer(session_id: str, body: QuizAnswer, db=Depends(connection)):
    result = answer(session_id, Answer(response=body.answer, card_id=body.card_id, elapsed_ms=body.elapsed_ms), db)
    response = {"answered": True, "correct": result["feedback"]["correct"], "user_answer": body.answer,
                "feedback": "Correct." if result["feedback"]["correct"] else "Incorrect.",
                "next_available": True, "progress": {"current": result["index"] + 1, "total": result["total"]}}
    if "answer" in result:
        response["correct_answer"] = result["answer"]
    return response


@app.get("/api/quiz/sessions/{session_id}/results")
def quiz_results(session_id: str, db=Depends(connection)):
    current = state(db, session_id)
    if not current["finished"]:
        raise HTTPException(409, "Finish the quiz before viewing results.")
    row = db.execute("SELECT cards FROM sessions WHERE id=?", (session_id,)).fetchone()
    cards = json.loads(row["cards"])
    answers = {item["card_index"]: item for item in db.execute("SELECT * FROM answers WHERE session_id=?", (session_id,))}
    return {"score": current["score"], "total": len(cards), "skipped": current["skipped"],
            "results": [{"card_id": card["card_id"], "question": card["front"], "correct_answer": card["back"],
                         "response": answers[i]["response"] if i in answers else "",
                         "correct": bool(answers[i]["correct"]) if i in answers else False,
                         "skipped": bool(answers[i]["skipped"]) if i in answers else True}
                        for i, card in enumerate(cards)]}


@app.post("/api/quiz/sessions/{session_id}/practice-missed")
def practice_missed(session_id: str, db=Depends(connection)):
    current = state(db, session_id)
    if not current["finished"]:
        raise HTTPException(409, "Finish the quiz before practicing missed cards.")
    result = start_quiz(StartQuiz(deck_id=current["deck_id"], policy=current["policy"], missed_session_id=session_id), db)
    return {"session_id": result["id"], **state(db, result["id"])}


@app.post("/api/quiz/sessions/{session_id}/{operation}")
def quiz_action(session_id: str, operation: Literal["skip", "next", "reveal", "hide-answer"],
                db=Depends(connection)):
    current = state(db, session_id)
    if operation == "next" and "feedback" not in current:
        raise HTTPException(409, "Answer or skip the current question first.")
    return action(session_id, Action(action="hide_answer" if operation == "hide-answer" else operation), db)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
