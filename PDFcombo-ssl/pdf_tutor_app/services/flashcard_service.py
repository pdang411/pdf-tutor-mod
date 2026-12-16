import json
import re
from difflib import SequenceMatcher

from fastapi import HTTPException

from ..config import get_settings
from .ollama_client import chat
from .openrouter_client import chat as openrouter_chat

MAX_CONTEXT_CHARS = 10000
MIN_EXCERPT_CHARS = 20
MIN_ANSWER_COVERAGE = 0.60
MIN_QUESTION_COVERAGE = 0.30


def generation_timeout_seconds() -> float:
    """Timeout advertised to browser clients for long generation jobs."""
    return get_settings().flashcard_timeout


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for",
    "from", "how", "in", "is", "it", "its", "of", "on", "or", "that", "the",
    "their", "this", "to", "was", "were", "what", "when", "where", "which",
    "who", "why", "with",
}


def is_duplicate_front(front: str, existing: list[str]) -> bool:
    normalized = re.sub(r"\W+", " ", front.lower()).strip()
    return any(
        normalized == prior
        or SequenceMatcher(None, normalized, prior).ratio() >= 0.92
        for prior in (re.sub(r"\W+", " ", item.lower()).strip() for item in existing)
    )


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _tokens(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z0-9]+", _normalise(text))
        if word not in STOPWORDS
    }


def _grounded_in_source(card: dict, context: str) -> bool:
    """Reject cards whose answer or topic is not supported by the PDF text."""
    excerpt = _normalise(card.get("source_excerpt", ""))
    source = _normalise(context)
    if len(excerpt) < MIN_EXCERPT_CHARS or excerpt not in source:
        return False

    excerpt_tokens = _tokens(excerpt)
    answer_tokens = _tokens(card["back"])
    if not excerpt_tokens or not answer_tokens:
        return False
    if len(answer_tokens & excerpt_tokens) / len(answer_tokens) < MIN_ANSWER_COVERAGE:
        return False

    question_tokens = _tokens(card["front"])
    if question_tokens:
        if len(question_tokens & excerpt_tokens) / len(question_tokens) < MIN_QUESTION_COVERAGE:
            return False
    return True


def _grounded_cards(content: str, context: str, count: int) -> list[dict]:
    parsed = _parse_cards(content)[:count]
    return [card for card in parsed if _grounded_in_source(card, context)][:count]


def _context_chunks(pages: list[tuple[int, str]], limit: int = MAX_CONTEXT_CHARS):
    chunk = []
    size = 0
    for page_number, text in pages:
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
        if not paragraphs:
            paragraphs = [text.strip()] if text.strip() else []
        for paragraph in paragraphs:
            page_label = f"[Page {page_number}]\n" if page_number else ""
            remaining = limit - size - len(page_label)
            if len(paragraph) > remaining and chunk:
                yield chunk
                chunk, size = [], 0
                remaining = limit - len(page_label)
            while len(paragraph) > remaining:
                piece = paragraph[:remaining]
                chunk.append((page_number, page_label + piece))
                yield chunk
                chunk, size = [], 0
                paragraph = paragraph[remaining:]
                remaining = limit - len(page_label)
            if paragraph:
                chunk.append((page_number, page_label + paragraph))
                size += len(page_label) + len(paragraph)
    if chunk:
        yield chunk


def _parse_cards(content: str) -> list[dict]:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    try:
        data = json.loads(cleaned)
        cards = data["cards"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError("Model did not return the required JSON schema.") from error
    if not isinstance(cards, list):
        raise ValueError("The cards field must be an array.")
    validated = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        front = card.get("front")
        back = card.get("back")
        if not isinstance(front, str) or not front.strip():
            continue
        if not isinstance(back, str) or not back.strip():
            continue
        start = card.get("source_page_start")
        end = card.get("source_page_end")
        if not isinstance(start, int) or start < 1:
            start = None
        if not isinstance(end, int) or end < 1:
            end = start
        validated.append(
            {
                "front": front.strip(),
                "back": back.strip(),
                "source_page_start": start,
                "source_page_end": end,
                "source_excerpt": str(card.get("source_excerpt") or "").strip()[:1000],
            }
        )
    if not validated:
        raise ValueError("Model returned no valid cards.")
    return validated


def _generate_chunk(
    context: str, count: int, difficulty: str, provider: str,
    model: str | None, excluded: list[str] | None = None,
) -> list[dict]:
    system_prompt = (
        "You are a strict document-grounded flashcard generator. The PDF excerpt is "
        "the only permitted source of facts. Your primary and only task is to create "
        "flashcards from that excerpt. Never use outside knowledge or general subject "
        "information. Never add, infer, complete, or guess facts, causes, purposes, "
        "numbers, names, procedures, or relationships that are not explicitly written "
        "in the excerpt. Do not create questions about subjects merely related to the "
        "excerpt. Difficulty changes wording only; it never permits outside knowledge. "
        "If the excerpt supports fewer than the requested cards, return fewer cards. "
        "Return strict JSON with a cards array. Each card has front, back, "
        "source_page_start, source_page_end, and source_excerpt. source_excerpt must "
        "be a verbatim contiguous quote copied from the PDF excerpt."
    )
    rules = [
        "1. First locate exact supporting text in the PDF excerpt.",
        "2. Copy that exact text verbatim into source_excerpt; do not paraphrase it.",
        "3. front must ask only about facts explicitly stated in source_excerpt.",
        "4. back must be directly stated in source_excerpt; copy it or minimally "
        "reorder its wording.",
        "5. Never use outside subject knowledge, even if it seems correct.",
        "6. If a card cannot be proven from source_excerpt, omit it. Returning zero "
        "cards is allowed.",
        "7. Use null for page numbers only if the source page is unknown.",
    ]
    if excluded:
        rules.append(
            "8. Do not repeat these already-created questions: "
            + "; ".join(excluded[:30])
        )
    prompt = (
        f"Create at most {count} concise {difficulty} flashcards ONLY from the PDF "
        "excerpt below.\n"
        "Strict rules:\n"
        + "\n".join(rules)
        + "\nFormat: "
        '{"cards":[{"front":"...","back":"...","source_page_start":1,'
        '"source_page_end":1,"source_excerpt":"..."}]}\n\n'
        f"PDF excerpt:\n{context}"
    )

    settings = get_settings()
    # Verbatim excerpts make 30-card decks much larger than a normal chat reply.
    dynamic_budget = count * 384 + len(context) // 3 + 1024
    max_tokens = max(settings.flashcard_max_tokens, min(dynamic_budget, 16384))

    def generate(messages):
        if provider == "openrouter":
            if not model:
                raise HTTPException(422, "Select an OpenRouter model.")
            return openrouter_chat(
                messages, model, temperature=0.1, max_tokens=max_tokens
            )
        return chat(
            messages,
            model=model,
            temperature=0.1,
            max_tokens=max_tokens,
        )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]
    content = generate(messages)
    try:
        grounded = _grounded_cards(content, context, count)
    except ValueError:
        grounded = []
    if grounded:
        return grounded

    repair = generate(
        [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    "Repair the output into strict JSON matching the requested cards "
                    "schema. Keep only cards directly supported by the PDF excerpt. "
                    "Delete any card that needs outside knowledge or inference. "
                    "source_excerpt must be copied verbatim from the PDF excerpt. "
                    "Do not add information. Return JSON only.\n\n"
                    f"PDF excerpt:\n{context}\n\nPrevious output:\n{content[:12000]}"
                ),
            },
        ]
    )
    try:
        grounded = _grounded_cards(repair, context, count)
    except ValueError as error:
        raise HTTPException(
            502, f"{'OpenRouter' if provider == 'openrouter' else 'Ollama'} returned malformed flashcard JSON after one repair attempt."
        ) from error
    if not grounded:
        raise HTTPException(422, "No flashcards could be verified against the PDF text.")
    return grounded


MAX_FILL_PASSES = 2
MAX_FILL_CHUNKS = 8


def generate_cards(
    pages: list[tuple[int, str]], count: int = 10, difficulty: str = "standard",
    provider: str = "ollama", model: str | None = None,
) -> list[dict]:
    if count < 1 or count > 30:
        raise HTTPException(422, "Card count must be between 1 and 30.")
    if difficulty not in {"easy", "standard", "challenging"}:
        raise HTTPException(422, "Difficulty must be easy, standard, or challenging.")
    chunks = list(_context_chunks(pages))
    if not chunks:
        raise HTTPException(422, "No extractable text was found in the selected source.")

    results: list[dict] = []
    seen: list[str] = []

    def remember(generated: list[dict], chunk: list[tuple[int, str]]) -> None:
        allowed_pages = {page for page, _ in chunk}
        for card in generated:
            start = card["source_page_start"]
            end = card["source_page_end"]
            if start not in allowed_pages:
                start = chunk[0][0] if len(allowed_pages) == 1 else None
            if end not in allowed_pages:
                end = start
            if not card["front"].strip() or is_duplicate_front(card["front"], seen):
                continue
            seen.append(re.sub(r"\W+", " ", card["front"].lower()).strip())
            card["source_page_start"] = start
            card["source_page_end"] = end
            results.append(card)
            if len(results) >= count:
                return

    for index, chunk in enumerate(chunks):
        if len(results) >= count:
            break
        remaining = count - len(results)
        chunks_left = len(chunks) - index
        # Ceiling division prevents a 30-card request across chunks from
        # returning only 26 cards because of repeated floor division.
        per_chunk = max(1, (remaining + chunks_left - 1) // chunks_left)
        context = "\n\n".join(text for _, text in chunk)
        generated = _generate_chunk(
            context, per_chunk, difficulty, provider, model
        )
        remember(generated, chunk)

    # Fill any shortfall without inventing facts: ask again for only the missing
    # cards and tell the model which questions already exist.
    for _ in range(MAX_FILL_PASSES):
        missing = count - len(results)
        if missing <= 0:
            break
        for chunk in chunks[:MAX_FILL_CHUNKS]:
            if len(results) >= count:
                break
            context = "\n\n".join(text for _, text in chunk)
            try:
                extra = _generate_chunk(
                    context, missing, difficulty, provider, model, excluded=seen
                )
            except HTTPException as error:
                if error.status_code in {422, 502, 503, 504}:
                    continue
                raise
            remember(extra, chunk)

    return results
