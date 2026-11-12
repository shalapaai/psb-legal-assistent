"""Explicit temporal metadata from corpus text, without selecting a current edition.

Only supported document-level formulations are parsed. Clause dates in laws,
filenames, approval dates and the system clock never determine validity.
Relations retain exact source spans; their conditions remain unexecuted text.
"""

from dataclasses import dataclass, replace
from datetime import date
import re

from legal_contracts import Contract, Document, DocumentKind, require_unique
from legal_search import document_numbers

_MONTHS = {
    name: number for number, name in enumerate((
        "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    ), 1)
}
_DATE = r"(?:\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+(?:" + "|".join(_MONTHS) + r")\s+\d{4})(?!\d)"
_VALUE = r"(?P<date>" + _DATE + ")"
_FLAGS = re.I | re.M


def _matching_text(text: str) -> str:
    """One-codepoint substitutions for matching only; offsets remain original."""
    return text.replace("\xa0", " ").replace("\u202f", " ")


@dataclass(frozen=True, slots=True)
class TemporalRelation(Contract):
    """Directed source -> target relation with an exact span in the source text."""

    source_document_id: str
    target_document_id: str
    kind: str
    locator: str | None
    quote: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class DocumentTimeline:
    documents: tuple[Document, ...]
    relations: tuple[TemporalRelation, ...]


def _parse_date(value: str) -> date | None:
    parts = value.casefold().split()
    try:
        if len(parts) == 1:
            day, month, year = map(int, value.split("."))
        else:
            day, month, year = int(parts[0]), _MONTHS[parts[1]], int(parts[2])
        return date(year, month, day)
    except (ValueError, KeyError):
        return None


def _dates_in(pattern: str, text: str) -> set[date | None]:
    return {_parse_date(match["date"]) for match in re.finditer(pattern, text, _FLAGS)}


def _one_date(dates: set[date | None]) -> date | None:
    return dates.pop() if len(dates) == 1 and None not in dates else None


def _date_in(pattern: str, text: str) -> date | None:
    return _one_date(_dates_in(pattern, text))


def _lines(document: Document) -> tuple[re.Match, ...]:
    return tuple(re.finditer(r"[^\r\n]+", document.text))


def _header(document: Document) -> str:
    lines = []
    for line in _lines(document)[:8]:
        if re.match(r"\s*\d+\.\s", line[0]):
            break
        lines.append(_matching_text(line[0]))
    return "\n".join(lines)


def _metadata(document: Document) -> Document:
    header = _header(document)
    text = _matching_text(document.text)
    snapshot = _date_in(r"^[ \t]*Дата выгрузки:\s*" + _VALUE, header)
    if document.kind == DocumentKind.LAW:
        return replace(document, snapshot_date=snapshot)

    signed = _one_date(
        _dates_in(r"^[^\r\n—–]*\bг\.[^\r\n—–]+[—–]\s*" + _VALUE
                  + r"\s*(?:г\.)?\s*$", header)
        | _dates_in(r"^[ \t]*(?:Исх\.|СЛУЖЕБНАЯ ЗАПИСКА)[^\r\n]*?\bот\s+" + _VALUE,
                    header)
    )
    edition = _date_in(r"^[ \t]*Редакция от\s+" + _VALUE
                       + r"(?=[ \t]*(?:$|\.(?:[ \t]|$)))", header)
    effective_dates = _dates_in(
        r"(?:^|\.\s+)(?:Действует|Вступает в силу) с\s+" + _VALUE, header,
    )
    signing_effect = re.search(
        r"^[ \t]*(?:\d+\.\d+\.\s*)?(?:Договор|Настоящее дополнительное соглашение)"
        r" вступает в силу с даты подписания\b", text, _FLAGS,
    )
    if signing_effect:
        effective_dates.add(signed)
    if re.search(r"^[ \t]*Исх\.", header, _FLAGS):
        effective_dates.update(_dates_in(
            r"^[ \t]*С\s+" + _VALUE + r"\s+г\.\s+до подписания любого договора\b",
            text,
        ))
    effective = _one_date(effective_dates)
    expires = _date_in(r"^[ \t]*РЕДАКЦИЯ УТРАТИЛА СИЛУ с\s+" + _VALUE, header)
    conditions = tuple(line[0] for line in _lines(document) if re.search(
        r"\bприменяется\b|\bдо подписания любого договора\b|"
        r"\bДоговор (?:действует до|заключ[её]н на неопредел[её]нный срок|"
        r"вступает в силу с даты подписания и действует до)\b", _matching_text(line[0]), re.I,
    ))
    if effective and expires and expires <= effective:
        effective = expires = None
    return replace(
        document, signed_at=signed, snapshot_date=snapshot,
        version_label=f"Редакция от {edition:%d.%m.%Y}" if edition else None,
        valid_from=effective, valid_to=expires,
        applicability="\n".join(conditions) or None,
    )


def _regulation_name(document: Document) -> str | None:
    if document.kind != DocumentKind.COMPANY:
        return None
    for line in _header(document).splitlines():
        if re.match(r"\s*РЕГЛАМЕНТ\s+", line, re.I):
            return " ".join(line.casefold().split())
    return None


def _relation(source: Document, targets: list[Document], kind: str,
              span: tuple[int, int], locator: str | None = None) -> TemporalRelation | None:
    if len(targets) != 1 or targets[0].document_id == source.document_id:
        return None
    start, end = span
    return TemporalRelation(
        source.document_id, targets[0].document_id, kind, locator,
        source.text[start:end], start, end,
    )


def _relations(documents: tuple[Document, ...]) -> tuple[TemporalRelation, ...]:
    result = []
    for source in documents:
        if source.kind != DocumentKind.COMPANY:
            continue
        header = _header(source)
        text = _matching_text(source.text)
        if re.match(r"\s*ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ\b", header, re.I):
            reference = re.search(r"^к договору[^\r\n]+", text, _FLAGS)
            change = re.search(r"^Изложить пункт ([\d.]+) договора[^\r\n]*", text, _FLAGS)
            if reference and change:
                numbers = document_numbers(reference[0])
                targets = [d for d in documents if d.kind == DocumentKind.COMPANY
                           and re.match(r"\s*ДОГОВОР\b", _header(d), re.I)
                           and numbers & document_numbers(d.title)]
                link = _relation(source, targets, "amends",
                                 (reference.start(), change.end()), "п. " + change[1])
                if link:
                    result.append(link)
        family = _regulation_name(source)
        for line in _lines(source):
            matching_line = _matching_text(line[0])
            replaced = re.search(r"Редакция от\s+" + _VALUE + r"\s+утрачивает силу", matching_line, re.I)
            if family and replaced and matching_line in header.splitlines():
                old_date = _parse_date(replaced["date"])
                label = f"Редакция от {old_date:%d.%m.%Y}" if old_date else None
                targets = [d for d in documents if label and d.version_label == label
                           and _regulation_name(d) == family]
                link = _relation(source, targets, "replaces", line.span())
                if link:
                    result.append(link)
            supplement = re.search(
                r"в дополнение к порядку, установленному п\.\s*(?P<locator>[\d.]+)"
                r"\s+Регламента\s+(?P<name>.+?)\s+\(ред\. от\s+" + _VALUE + r"\)",
                matching_line, re.I,
            )
            if supplement:
                edition = _parse_date(supplement["date"])
                label = f"Редакция от {edition:%d.%m.%Y}" if edition else None
                name = "регламент " + " ".join(supplement["name"].casefold().split())
                targets = [d for d in documents if label and d.version_label == label
                           and (_regulation_name(d) == name
                                or (_regulation_name(d) or "").startswith(name + " "))]
                link = _relation(source, targets, "supplements", line.span(),
                                 "п. " + supplement["locator"])
                if link:
                    result.append(link)
    return tuple(sorted(result, key=lambda link: (
        link.source_document_id, link.target_document_id, link.kind, link.start,
    )))


def build_timeline(documents: tuple[Document, ...]) -> DocumentTimeline:
    """Enrich corpus metadata and explicit links without dropping old/future text.

    No inference from the largest date or today's date. Expiry wording and
    conditional renewals stay in applicability unless an exclusive endpoint is
    explicit. Approval of a regulation does not establish its start of validity.
    """
    require_unique(tuple(d.document_id for d in documents), "documents")
    enriched = tuple(_metadata(document) for document in documents)
    return DocumentTimeline(enriched, _relations(enriched))
