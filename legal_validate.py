"""Strict draft validation against a closed, server-owned source registry.

Checks structure and source identity, not legal entailment or applicability.
No model calls, file reads or output during imports or validation.
"""

from collections.abc import Mapping
import json

from legal_contracts import Answer, AnswerStatus, Claim, Document, Evidence, Passage, Query

MAX_DRAFT_CHARS = 100_000


class ValidationError(ValueError):
    """Safe diagnostics: never expose raw draft contents or underlying errors."""


DRAFT_FIELDS = {"status", "claims", "missing_information", "clarification_question", "reason"}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Повторяющийся ключ JSON")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("Некорректная константа JSON")


def _decode(
    text: str, query: Query, passages: Mapping[str, Passage],
) -> Answer:
    if not isinstance(text, str):
        raise ValueError("Ответ модели должен быть строкой JSON")
    data = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(data, dict) or set(data) != DRAFT_FIELDS:
        raise ValueError("Поля черновика не соответствуют контракту")
    status = AnswerStatus(data["status"])
    if status is AnswerStatus.TECHNICAL_ERROR:
        raise ValueError("Модель не определяет технические сбои сервиса")
    if not isinstance(data["claims"], list) or not isinstance(data["missing_information"], list):
        raise ValueError("Нужны массивы claims и missing_information")
    claims = []
    sources = []
    used = set()
    for item in data["claims"]:
        if not isinstance(item, dict) or set(item) != {"text", "passage_ids"}:
            raise ValueError("Некорректные поля утверждения")
        if not isinstance(item["passage_ids"], list):
            raise ValueError("passage_ids должен быть массивом")
        claim = Claim(text=item["text"], passage_ids=tuple(item["passage_ids"]))
        for pid in claim.passage_ids:
            if pid not in passages:
                raise ValueError("Утверждение ссылается на фрагмент вне контекста")
            if pid not in used:
                passage = passages[pid]
                sources.append(Evidence(pid, passage.document_id, passage.text))
                used.add(pid)
        claims.append(claim)
    # This structured draft is validated before the caller renders a public answer.
    body = "\n".join(claim.text for claim in claims) or data["clarification_question"] or data["reason"] or "Недостаточно подтверждающих сведений."
    return Answer(
        request_id=query.request_id, status=status, answer_text=body,
        claims=tuple(claims), sources=tuple(sources),
        missing_information=tuple(data["missing_information"]),
        clarification_question=data["clarification_question"], reason=data["reason"],
    )


def validate_answer(
    answer: Answer, query: Query, documents: Mapping[str, Document],
    passages: Mapping[str, Passage],
) -> None:
    """Check an existing Answer's sources/quotes against selected trusted data.

    The registry must come from the application, never from the model response.
    Passing the whole corpus would defeat the selected-context restriction.
    """
    try:
        if not isinstance(answer, Answer):
            raise TypeError("Нужен Answer")
        answer.validate_for(query, documents, passages)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValidationError("Ответ не прошёл проверку структуры и оснований.") from None


def validate_draft(
    text: str, query: Query, documents: Mapping[str, Document],
    passages: Mapping[str, Passage],
) -> Answer:
    """Return a validated structured draft, or raise ValidationError.

    Model supplies only status/claims/gaps/question/reason. Evidence, request ID,
    filenames, locators and quotes are owned by the server. Rendering follows
    this gate; raw model answer_text is never accepted as a ready answer.
    """
    try:
        if not isinstance(text, str) or len(text) > MAX_DRAFT_CHARS:
            raise ValueError("Слишком большой или нетекстовый черновик")
        if not isinstance(query, Query):
            raise TypeError("Нужен Query")
        if not isinstance(documents, Mapping) or not isinstance(passages, Mapping):
            raise TypeError("Нужны реестры источников")
        for pid, passage in passages.items():
            if not isinstance(passage, Passage) or pid != passage.passage_id:
                raise ValueError("Подменён ключ фрагмента")
            document = documents[passage.document_id]
            if not isinstance(document, Document):
                raise TypeError("Нужен Document")
            passage.validate_in(document)
        answer = _decode(text, query, passages)
        validate_answer(answer, query, documents, passages)
        return answer
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValidationError("Черновик не прошёл проверку структуры и оснований.") from None
