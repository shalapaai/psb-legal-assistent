"""Deterministic plain-text rendering; no model calls or fabricated source labels."""

from collections.abc import Mapping

from legal_contracts import Answer, AnswerStatus, Document, Passage


def _line(text: str) -> str:
    return " ".join(text.split())


def render_answer(
    answer: Answer, documents: Mapping[str, Document], passages: Mapping[str, Passage],
) -> str:
    """Render claims, limitations and existing references for both CSV and web.

    Incoming answer_text is deliberately ignored: only structured fields are
    rendered. Caller must also validate the request identity with validate_for.
    """
    if not isinstance(answer, Answer):
        raise TypeError("Ожидается Answer")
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
    text = "\n\n".join(block for block in blocks if block)
    if not text.strip() or len(text) > 10_000:
        raise ValueError("Итоговый текст пуст или превышает 10 000 символов")
    return text
