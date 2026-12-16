import re
from io import BytesIO

import pymupdf as fitz
from openpyxl import load_workbook


def extract_questions_from_excel(file_bytes: bytes) -> list[tuple[str, str]]:
    workbook = load_workbook(BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        rows = workbook.active.iter_rows(min_col=1, max_col=2, values_only=True)
        next(rows, None)
        return [
            (str(question).strip(), str(answer).strip())
            for question, answer in rows
            if question and answer and str(question).strip() and str(answer).strip()
        ]
    finally:
        workbook.close()


def _parse_qa_lines(lines: list[str]) -> list[tuple[str, str]]:
    questions = []
    current_question = None
    for line in lines:
        question_match = re.match(
            r"^(?:Question\s*\d*[.:]|Q\d*[.:])\s*(.*)", line, re.IGNORECASE
        )
        answer_match = re.match(
            r"^(?:Answer\s*\d*[.:]|A\d*[.:])\s*(.*)", line, re.IGNORECASE
        )
        if question_match:
            current_question = question_match.group(1).strip()
        elif answer_match and current_question:
            answer = answer_match.group(1).strip()
            if current_question and answer:
                questions.append((current_question, answer))
            current_question = None
    if questions:
        return questions

    for line in lines:
        if "\t" in line:
            question, answer = line.split("\t", 1)
            if question.strip() and answer.strip():
                questions.append((question.strip(), answer.strip()))
    if questions:
        return questions

    for index, line in enumerate(lines[:-1]):
        answer = lines[index + 1]
        if "?" in line and answer and len(answer) < 200:
            questions.append((line, answer))
    return questions


def _extract_keyword_qa(text: str) -> list[tuple[str, str]]:
    question_matches = [
        (match.start(), match.group(1).strip())
        for match in re.finditer(r"Question:\s*(.*?)\?", text, re.IGNORECASE | re.DOTALL)
        if match.group(1).strip()
    ]
    answer_matches = []
    for match in re.finditer(
        r"Answer:\s*(.*?)(?=Question:|\Z)", text, re.IGNORECASE | re.DOTALL
    ):
        block = match.group(1).strip()
        if not block:
            continue
        reference_match = re.search(r"\(Reference:[^)]*\)", block, re.IGNORECASE)
        reference = reference_match.group(0) if reference_match else ""
        answer_text = block.replace(reference, "", 1).strip() if reference else block
        periods = [index for index, character in enumerate(answer_text) if character == "."]
        if len(periods) >= 2:
            answer_text = answer_text[: periods[1] + 1].strip()
        elif periods:
            answer_text = answer_text[: periods[0] + 1].strip()
        if reference:
            answer_text += " " + reference
        answer_matches.append((match.start(), answer_text))

    pairs = []
    question_index = answer_index = 0
    while question_index < len(question_matches) and answer_index < len(answer_matches):
        if question_matches[question_index][0] < answer_matches[answer_index][0]:
            pairs.append(
                (
                    question_matches[question_index][1],
                    answer_matches[answer_index][1],
                )
            )
            question_index += 1
            answer_index += 1
        else:
            answer_index += 1
    return pairs


def extract_questions_from_pdf(
    file_bytes: bytes, enable_ocr: bool = False
) -> list[tuple[str, str]]:
    try:
        with fitz.open(stream=file_bytes, filetype="pdf") as document:
            text = "\n".join(page.get_text("text") for page in document)
    except Exception as primary_error:
        try:
            from PyPDF2 import PdfReader

            reader = PdfReader(BytesIO(file_bytes))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as fallback_error:
            raise ValueError(
                f"PDF text extraction failed with PyMuPDF and PyPDF2: {fallback_error}"
            ) from primary_error
    questions = _extract_keyword_qa(text)
    if not questions:
        questions = _parse_qa_lines(
            [line.strip() for line in text.splitlines() if line.strip()]
        )
    if not questions and enable_ocr:
        from .pdf_service import ocr_document_text

        questions = _parse_qa_lines(
            [line.strip() for line in ocr_document_text(file_bytes).splitlines() if line.strip()]
        )
    return questions
