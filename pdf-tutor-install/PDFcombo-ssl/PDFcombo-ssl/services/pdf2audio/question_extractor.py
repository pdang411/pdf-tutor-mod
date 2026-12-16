"""Extract numbered questions from quiz-result style PDF text.

Handles the Prepware "1. Question? / A. / B. / C. / explanation" format
so the podcast transcript covers every question up to a configurable
maximum (default auto-detect with a 200-question cap).
"""

import re
import difflib


QUESTION_PAT = re.compile(
    r"^\s*(\d+)\.\s+(.+)",
    re.MULTILINE,
)

OPTION_PAT = re.compile(
    r"^\s*([A-Z])\.\s+(.+)",
    re.MULTILINE,
)

EXPLANATION_SKIP = re.compile(
    r"^\s*(?:ASA Question Number|Category|Reference|AKTR|"
    r"https?://|View performance|Export as PDF)\s*[:.]?",
    re.IGNORECASE | re.MULTILINE,
)


def _stem(word):
    return re.sub(r"(?:s|es|ed|ing)$", "", word)


_STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been",
    "to", "of", "in", "on", "for", "and", "or", "not",
    "by", "with", "that", "this", "than", "as", "it", "its",
}


def _words(text):
    return {
        _stem(w)
        for w in re.findall(r"[a-z0-9]+", text.lower())
        if w not in _STOP_WORDS and len(w) > 2
    }


def extract_numbered_questions(text, max_questions=200, marked_lines=None):
    """Extract (question, answer) pairs from a numbered quiz format.

    Auto-detects the number of questions present and caps the result
    at ``max_questions`` (default 200). Returns an empty list when the
    format is not recognized (fewer than 3 numbered questions).

    ``marked_lines`` is an optional iterable of canonicalized option
    lines that carry a visual "correct answer" signal in the PDF
    (e.g. a green check mark next to the option). When an option
    matches a marked line, it is chosen as the answer over the
    explanation word-overlap heuristic.
    """
    marked = set(marked_lines or ())
    matches = list(QUESTION_PAT.finditer(text))
    if len(matches) < 3:
        return []

    if len(matches) > max_questions:
        matches = matches[:max_questions]

    pairs = []
    for idx, m in enumerate(matches):
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        block = text[start:end]

        opt_matches = list(OPTION_PAT.finditer(block))
        if not opt_matches:
            continue

        q_text = m.group(2).strip()
        options = {}
        for om in opt_matches:
            options[om.group(1)] = om.group(2).strip()

        explanation = ""
        last_opt_end = opt_matches[-1].end()
        after_opts = block[last_opt_end:]
        lines = []
        for ln in after_opts.split("\n"):
            stripped = ln.strip()
            if not stripped:
                continue
            if EXPLANATION_SKIP.match(stripped):
                break
            lines.append(stripped)
        explanation = " ".join(lines)

        correct_letter = _match_marked_letter(
            options, marked
        )

        if correct_letter is None and explanation and options:
            exp_words = _words(explanation)
            best_key = None
            best_overlap = 0
            best_ratio = 0.0
            for letter, opt_text in options.items():
                opt_words = _words(opt_text)
                overlap = len(opt_words.intersection(exp_words))
                ratio = difflib.SequenceMatcher(
                    None, explanation.lower(), opt_text.lower()
                ).ratio()
                if opt_words and (
                    overlap > best_overlap
                    or (overlap == best_overlap and ratio > best_ratio)
                ):
                    best_overlap = overlap
                    best_ratio = ratio
                    best_key = letter
            correct_letter = best_key

        if correct_letter and correct_letter in options:
            answer = f"{correct_letter}. {options[correct_letter]}"
        elif options:
            first = sorted(options.keys())[0]
            answer = f"{first}. {options[first]}"
        else:
            answer = explanation or q_text

        pairs.append((q_text, answer, explanation))

    return pairs


def _match_marked_letter(options, marked):
    """Return the option letter whose line matches a green-marked line."""
    if not marked:
        return None

    best_letter = None
    best_ratio = 0.0

    for letter, opt_text in options.items():
        canon_full = re.sub(
            r"\s+", " ", f"{letter}. {opt_text}"
        ).strip(".:- ").lower()
        canon_text = re.sub(
            r"\s+", " ", opt_text
        ).strip(".:- ").lower()

        for marked_line in marked:
            if (
                marked_line == canon_full
                or marked_line == canon_text
                or canon_full in marked_line
                or canon_text in marked_line
            ):
                return letter

            ratio = max(
                difflib.SequenceMatcher(
                    None, canon_full, marked_line
                ).ratio(),
                difflib.SequenceMatcher(
                    None, canon_text, marked_line
                ).ratio(),
            )
            if ratio > best_ratio:
                best_ratio = ratio
                best_letter = letter

    if best_letter is not None and best_ratio >= 0.9:
        return best_letter

    return None


def questions_to_source(pairs, numbered=True):
    """Render Q/A triples into a compact source block for the podcast.

    Each triple is (question, answer_text, explanation).  The source
    block makes the correct answer explicit so the LLM can confirm it
    in the dialog.
    """
    lines = []
    for i, triple in enumerate(pairs, 1):
        q, a, exp = triple[0], triple[1], triple[2] if len(triple) > 2 else ""
        if numbered:
            block = f"Q{i}. {q}\nCorrect answer: {a}"
        else:
            block = f"{q}\nCorrect answer: {a}"
        if exp:
            block += f"\nExplanation: {exp}"
        lines.append(block)
    return "\n\n".join(lines)


def detect_question_count(text, max_questions=200):
    """Report how many numbered questions the text contains (capped)."""
    return len(extract_numbered_questions(text, max_questions=max_questions))