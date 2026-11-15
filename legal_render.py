"""Deterministic plain-text rendering; no model calls or fabricated source labels."""

from collections.abc import Mapping
from dataclasses import replace
import re

from legal_contracts import Answer, AnswerStatus, Document, Passage


def _line(text: str) -> str:
    return " ".join(text.split())


_INTRO = re.compile(
    r'^(?:Согласно предоставленным (?:документам|материалам),\s*'
    r'|На основании предоставленных документов можно сделать следующий вывод:\s*)', re.I)
_BREAK = re.compile(r'\n{2,}|(?<=[.!?])\s+(?=[А-ЯЁA-Z])')
_ABBREVIATION = re.compile(
    r'\b(?:[А-ЯЁA-Z]|ст|п|пп|ч|абз|г|ул|д|стр|им|т|др|пр|руб|коп|см|ред|\d+)\.$', re.I)


def concise_text(text: str) -> str:
    """Remove a fixed metatext prefix and adjacent exact repetitions only.

    No paraphrase, word-count clipping, fuzzy matching or reordering: a similar
    sentence can contain a different condition, source, person or exception.
    Boundaries inside quotations, initials and legal abbreviations stay intact.
    """
    original = text.strip()
    text = _INTRO.sub('', original).strip() or original
    if text != original:
        text = text[:1].upper() + text[1:]
    pieces, start, separator, previous = [], 0, '', None
    for boundary in _BREAK.finditer(text):
        prefix = text[:boundary.start()]
        if prefix.count('«') > prefix.count('»') or prefix.count('"') % 2:
            continue
        if '\n\n' not in boundary.group() and _ABBREVIATION.search(prefix):
            continue
        unit = text[start:boundary.start()].strip()
        key = _line(unit)
        if key and key != previous:
            pieces.append(separator + unit)
        previous = key
        start, separator = boundary.end(), boundary.group()
    unit = text[start:].strip()
    if unit and _line(unit) != previous:
        pieces.append(separator + unit)
    return ''.join(pieces)


def compact_answer(answer: Answer) -> Answer:
    """Keep structured web claims and CSV text consistent without losing evidence."""
    claims, seen = [], set()
    for claim in answer.claims:
        text = concise_text(claim.text)
        key = (_line(text), frozenset(claim.passage_ids))
        if key not in seen:
            claims.append(replace(claim, text=text))
            seen.add(key)
    gaps = tuple(dict.fromkeys(_line(item) for item in answer.missing_information))
    return replace(answer, claims=tuple(claims), missing_information=gaps)


def render_answer(
    answer: Answer, documents: Mapping[str, Document], passages: Mapping[str, Passage],
) -> str:
    """Render claims, limitations and existing references for both CSV and web.

    Incoming answer_text is deliberately ignored: only structured fields are
    rendered. Caller must also validate the request identity with validate_for.
    """
    if not isinstance(answer, Answer):
        raise TypeError("Ожидается Answer")
    answer = compact_answer(answer)
    numbers = {source.passage_id: index for index, source in enumerate(answer.sources, 1)}
    labels = []
    for source in answer.sources:
        try:
            document = documents[source.document_id]
            passage = passages[source.passage_id]
        except KeyError:
            raise ValueError("Источник отсутствует в доверенном реестре") from None
        source.validate_in(passage, document)
        title = _line(document.title)
        if document.version_label:
            title += ", редакция " + _line(document.version_label)
        if passage.locator:
            locator = _line(passage.locator)
        else:
            excerpt = _line(passage.text)
            locator = "фрагмент «" + excerpt[:160] + ("…»" if len(excerpt) > 160 else "»")
        labels.append(f"[{numbers[source.passage_id]}] {title} — {locator}")

    blocks = []
    if answer.status is AnswerStatus.REFUSED_ILLEGAL:
        blocks.extend(["Не могу помогать с противоправными действиями.", answer.reason])
    elif answer.status is AnswerStatus.OUT_OF_SCOPE:
        blocks.extend(["Я отвечаю на юридические вопросы по предоставленным документам.", answer.reason])
    elif answer.status is AnswerStatus.TECHNICAL_ERROR:
        blocks.extend(["Не удалось сформировать проверяемый ответ.", answer.reason, "Повторите запрос позже."])
    elif answer.status is AnswerStatus.INSUFFICIENT_EVIDENCE:
        blocks.append("По переданным фрагментам не удалось обосновать ответ.")

    for claim in answer.claims:
        citations = ", ".join(str(numbers[pid]) for pid in claim.passage_ids)
        blocks.append(f"{claim.text} [{citations}]")
    if answer.missing_information:
        heading = "Нужно уточнить:" if answer.status is AnswerStatus.CLARIFICATION else "Не установлено:"
        blocks.append(heading + "\n" + "\n".join("- " + item for item in answer.missing_information))
    if answer.clarification_question:
        blocks.append(answer.clarification_question)
    if labels:
        blocks.append("Основания:\n" + "\n".join(labels))
    text = "\n\n".join(dict.fromkeys(block for block in blocks if block))
    if not text.strip() or len(text) > 10_000:
        raise ValueError("Итоговый текст пуст или превышает 10 000 символов")
    return text
