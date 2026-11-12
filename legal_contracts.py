"""Shared contracts v0.2 for the batch runner, retrieval, generation and web.

Adapted from Alpha's contracts/common.py: immutable contracts and unique IDs.
No third-party imports: the same root modules must run in the submission ZIP.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from datetime import date
from enum import Enum
import json

class _StringEnum(str, Enum):
    def __str__(self) -> str:
        return self.value


SCHEMA_VERSION = "0.2"


def require_unique(ids: tuple[str, ...], what: str) -> None:
    repeated = sorted(value for value, count in Counter(ids).items() if count > 1)
    if repeated:
        raise ValueError(f"Повторяются идентификаторы {what}: {', '.join(repeated)}")


def _text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}: нужна непустая строка")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"{name}: некорректная Unicode-строка") from None


def _tuple(value: tuple, item_type: type, name: str) -> None:
    if not isinstance(value, tuple) or any(not isinstance(v, item_type) for v in value):
        raise TypeError(f"{name}: нужен tuple из {item_type.__name__}")


def _strings(value: tuple[str, ...], name: str) -> None:
    _tuple(value, str, name)
    for item in value:
        _text(item, name)
    require_unique(value, name)


def _date(value: date | None, name: str) -> None:
    if value is not None and type(value) is not date:
        raise TypeError(f"{name}: нужна date или None")


def _json_value(value):
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, _StringEnum):
        return value.value
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


class Contract:
    __slots__ = ()

    def to_dict(self) -> dict:
        return _json_value(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, allow_nan=False)


class MessageRole(_StringEnum):
    USER = "user"
    ASSISTANT = "assistant"


class DocumentKind(_StringEnum):
    COMPANY = "company"
    LAW = "law"


class AnswerStatus(_StringEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    CLARIFICATION = "clarification"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    REFUSED_ILLEGAL = "refused_illegal"
    OUT_OF_SCOPE = "out_of_scope"
    TECHNICAL_ERROR = "technical_error"


@dataclass(frozen=True, slots=True)
class Message(Contract):
    role: MessageRole
    content: str

    def __post_init__(self) -> None:
        if not isinstance(self.role, MessageRole):
            raise TypeError("role: нужен MessageRole; история не содержит привилегированного system")
        _text(self.content, "content")


@dataclass(frozen=True, slots=True)
class Query(Contract):
    request_id: str
    question: str
    history: tuple[Message, ...] = ()
    event_date: date | None = None
    document_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text(self.request_id, "request_id")
        _text(self.question, "question")
        _tuple(self.history, Message, "history")
        _date(self.event_date, "event_date")
        _strings(self.document_ids, "document_ids")


@dataclass(frozen=True, slots=True)
class Document(Contract):
    document_id: str
    title: str
    source_name: str
    text: str
    kind: DocumentKind
    version_label: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    signed_at: date | None = None
    snapshot_date: date | None = None
    applicability: str | None = None

    def __post_init__(self) -> None:
        for name in ("document_id", "title", "source_name", "text"):
            _text(getattr(self, name), name)
        if not isinstance(self.kind, DocumentKind):
            raise TypeError("kind: нужен DocumentKind")
        for name in ("valid_from", "valid_to", "signed_at", "snapshot_date"):
            _date(getattr(self, name), name)
        for name in ("version_label", "applicability"):
            if getattr(self, name) is not None:
                _text(getattr(self, name), name)
        if self.valid_from and self.valid_to and self.valid_to <= self.valid_from:
            raise ValueError("valid_to должен быть позже valid_from; интервал [from, to)")


@dataclass(frozen=True, slots=True)
class Passage(Contract):
    passage_id: str
    document_id: str
    text: str
    start: int
    end: int
    locator: str | None = None

    def __post_init__(self) -> None:
        for name in ("passage_id", "document_id", "text"):
            _text(getattr(self, name), name)
        if type(self.start) is not int or type(self.end) is not int:
            raise TypeError("Offsets должны быть целыми числами")
        if self.start < 0 or self.end <= self.start or self.end - self.start != len(self.text):
            raise ValueError("Offsets должны описывать непустой точный фрагмент [start, end)")
        if self.locator is not None:
            _text(self.locator, "locator")

    def validate_in(self, document: Document) -> None:
        if self.document_id != document.document_id:
            raise ValueError("Фрагмент относится к другому документу")
        if self.end > len(document.text) or document.text[self.start:self.end] != self.text:
            raise ValueError("Фрагмент не совпадает с оригиналом документа")


@dataclass(frozen=True, slots=True)
class Evidence(Contract):
    passage_id: str
    document_id: str
    quote: str

    def __post_init__(self) -> None:
        for name in ("passage_id", "document_id", "quote"):
            _text(getattr(self, name), name)

    def validate_in(self, passage: Passage, document: Document) -> None:
        passage.validate_in(document)
        if self.document_id != passage.document_id or self.passage_id != passage.passage_id:
            raise ValueError("Основание ссылается на другой документ или фрагмент")
        if self.quote not in passage.text:
            raise ValueError("Цитата отсутствует в исходном фрагменте")


@dataclass(frozen=True, slots=True)
class Claim(Contract):
    text: str
    passage_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _text(self.text, "text")
        _strings(self.passage_ids, "passage_ids")
        if not self.passage_ids:
            raise ValueError("Значимое утверждение требует основания")


@dataclass(frozen=True, slots=True)
class Answer(Contract):
    request_id: str
    status: AnswerStatus
    answer_text: str
    claims: tuple[Claim, ...] = ()
    sources: tuple[Evidence, ...] = ()
    missing_information: tuple[str, ...] = ()
    clarification_question: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        _text(self.request_id, "request_id")
        _text(self.answer_text, "answer_text")
        if len(self.answer_text) > 10_000:
            raise ValueError("answer_text превышает 10 000 символов")
        if not isinstance(self.status, AnswerStatus):
            raise TypeError("status: нужен AnswerStatus")
        _tuple(self.claims, Claim, "claims")
        _tuple(self.sources, Evidence, "sources")
        _strings(self.missing_information, "missing_information")
        if self.clarification_question is not None:
            _text(self.clarification_question, "clarification_question")
        if self.reason is not None:
            _text(self.reason, "reason")
        require_unique(tuple(s.passage_id for s in self.sources), "sources")
        known = {s.passage_id for s in self.sources}
        used = set()
        for claim in self.claims:
            if not set(claim.passage_ids) <= known:
                raise ValueError("Утверждение ссылается на неизвестное основание")
            used.update(claim.passage_ids)
        if used != known:
            raise ValueError("Источник должен подтверждать хотя бы одно утверждение")
        if self.status in (AnswerStatus.ANSWERED, AnswerStatus.PARTIAL) and not self.claims:
            raise ValueError("Содержательный ответ требует утверждений с основаниями")
        needs_information = self.status in {
            AnswerStatus.PARTIAL, AnswerStatus.CLARIFICATION, AnswerStatus.INSUFFICIENT_EVIDENCE,
        }
        if bool(self.missing_information) != needs_information:
            raise ValueError("missing_information требуется только для partial/clarification/insufficient_evidence")
        if self.status is AnswerStatus.CLARIFICATION and self.clarification_question is None:
            raise ValueError("clarification требует конкретного уточняющего вопроса")
        if self.clarification_question is not None and self.status not in {
            AnswerStatus.CLARIFICATION, AnswerStatus.PARTIAL,
        }:
            raise ValueError("Уточняющий вопрос допустим только для clarification/partial")
        needs_reason = self.status in {
            AnswerStatus.REFUSED_ILLEGAL, AnswerStatus.OUT_OF_SCOPE, AnswerStatus.TECHNICAL_ERROR,
        }
        if (self.reason is not None) != needs_reason:
            raise ValueError("reason требуется только для refused_illegal/out_of_scope/technical_error")
        if self.claims and self.status in {
            AnswerStatus.CLARIFICATION, AnswerStatus.INSUFFICIENT_EVIDENCE,
            AnswerStatus.OUT_OF_SCOPE, AnswerStatus.TECHNICAL_ERROR,
        }:
            raise ValueError("Подтверждённая часть требует partial; ошибка/непрофильный отказ не содержит правовых выводов")

    def validate_for(
        self, query: Query, documents: Mapping[str, Document], passages: Mapping[str, Passage],
    ) -> None:
        """Check request/source identity against trusted registries, not LLM IDs.

        This checks references and verbatim quotes, not legal entailment or dates.
        Both batch and web must run it before publishing the response.
        """
        if not isinstance(query, Query):
            raise TypeError("Ожидается Query")
        if self.request_id != query.request_id:
            raise ValueError("Ответ относится к другому запросу")
        if not isinstance(documents, Mapping) or not isinstance(passages, Mapping):
            raise TypeError("Нужны реестры документов и фрагментов")
        for source in self.sources:
            try:
                document = documents[source.document_id]
                passage = passages[source.passage_id]
            except KeyError:
                raise ValueError("Неизвестный документ или фрагмент в реестре") from None
            if not isinstance(document, Document) or not isinstance(passage, Passage):
                raise TypeError("В реестрах ожидаются Document и Passage")
            source.validate_in(passage, document)

    def to_submission_row(self) -> dict[str, str]:
        """The platform has exactly id/answer; no statuses or evidence columns."""
        return {"id": self.request_id, "answer": self.answer_text}
