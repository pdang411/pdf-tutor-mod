import difflib
import os
import re


SIMILARITY_THRESHOLD = float(os.getenv("ANSWER_SIMILARITY_THRESHOLD", "0.65"))


def _normalize(answer: str) -> str:
    return re.sub(r"[^a-z0-9\s]", "", answer.strip().lower()).strip()


def check_answer(user_answer: str, correct_answer: str) -> bool:
    user_normalized = _normalize(user_answer)
    correct_normalized = _normalize(correct_answer)
    if user_normalized == correct_normalized:
        return True
    if correct_normalized in user_normalized or user_normalized in correct_normalized:
        return True
    return (
        difflib.SequenceMatcher(None, user_normalized, correct_normalized).ratio()
        >= SIMILARITY_THRESHOLD
    )
