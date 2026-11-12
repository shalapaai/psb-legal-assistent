"""Explicit temporal metadata from corpus text, without selecting a current edition.

Only supported document-level formulations are parsed. Clause dates in laws,
filenames, approval dates and the system clock never determine validity.
Relations retain exact source spans; their conditions remain unexecuted text.
"""

from dataclasses import dataclass, replace
import calendar
from datetime import date, timedelta
import re

from legal_contracts import Contract, Document, DocumentKind, MessageRole, Query, require_unique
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


@dataclass(frozen=True, slots=True)
class EventPeriod(Contract):
    """Literal inclusive period plus a relation; never a guessed event day."""

    first_day: date
    last_day: date
    precision: str
    role: str
    source: str
    relation: str = 'within'


_MONTH_FORMS = (
    ('январь', 'января', 'январе'), ('февраль', 'февраля', 'феврале'),
    ('март', 'марта', 'марте'), ('апрель', 'апреля', 'апреле'),
    ('май', 'мая', 'мае'), ('июнь', 'июня', 'июне'),
    ('июль', 'июля', 'июле'), ('август', 'августа', 'августе'),
    ('сентябрь', 'сентября', 'сентябре'), ('октябрь', 'октября', 'октябре'),
    ('ноябрь', 'ноября', 'ноябре'), ('декабрь', 'декабря', 'декабре'),
)
_MONTH_NUMBERS = {form: i for i, forms in enumerate(_MONTH_FORMS, 1) for form in forms}


def _event_role(prefix: str, suffix: str) -> str:
    # A prior sentence's specification date must not label a later approval.
    prefix = re.split(r'(?<!\bг)\.\s+|[!?;]\s*|\n', prefix, flags=re.I)[-1]
    if re.search(r'\bне\s*$|\bне\s+(?:был[ао]?\s+)?подписан\w*\s*$', prefix, re.I):
        return 'negated_date'
    markers = list(re.finditer(r'спецификац\w*|достав\w*|поставк\w*|выпущ\w*|выпуск\w*|эмисси\w*|соглас\w*|одобр\w*',
                              prefix[-90:], re.I))
    if not markers:
        markers = list(re.finditer(r'спецификац\w*|достав\w*|поставк\w*|выпущ\w*|выпуск\w*|эмисси\w*|соглас\w*|одобр\w*',
                                  re.split(r'[,;?!]', suffix[:45])[0], re.I))[:1]
    if markers:
        value = markers[-1][0].casefold()
        if value.startswith('спецификац'):
            return 'specification'
        if value.startswith(('достав', 'поставк')):
            return 'delivery'
        return 'issue' if value.startswith(('выпущ', 'выпуск', 'эмисси')) else 'event'
    if re.search(r'(?:редакци\w*|закон\w*|письм\w*)[^\n]{0,35}\bот\s*$', prefix, re.I):
        return 'reference'
    return 'event'


def _event_periods(text: str, source: str) -> tuple[tuple[EventPeriod, ...], tuple[str, ...]]:
    text = _matching_text(text)
    occupied = []
    result = []
    errors = []
    patterns = (
        ('year_range', r'(?<![\w/.-])[12]\d{3}\s*[-–—]\s*[12]\d{3}(?![\w/.-])'),
        ('day', r'(?<!\d)[12]\d{3}-\d{2}-\d{2}(?!\d)'),
        ('day', _DATE),
        ('month', r'\b(?:' + '|'.join(_MONTH_NUMBERS) + r')\s+[12]\d{3}\b'),
        ('year', r'(?<![\w/.-])[12]\d{3}(?![\w/.-])'),
    )
    for precision, pattern in patterns:
        for match in re.finditer(pattern, text, re.I):
            if any(match.start() < end and match.end() > start for start, end in occupied):
                continue
            occupied.append(match.span())
            value = match[0]
            try:
                if precision == 'day':
                    first = date.fromisoformat(value) if '-' in value else _parse_date(value)
                    if first is None:
                        raise ValueError()
                    last = first
                elif precision == 'month':
                    name, year = value.casefold().split()
                    month = _MONTH_NUMBERS[name]
                    first = date(int(year), month, 1)
                    last = date(first.year, month, calendar.monthrange(first.year, month)[1])
                elif precision == 'year_range':
                    begin, finish = re.split(r'\s*[-–—]\s*', value)
                    first, last = date(int(begin), 1, 1), date(int(finish), 12, 31)
                    if last < first:
                        raise ValueError()
                else:
                    first, last = date(int(value), 1, 1), date(int(value), 12, 31)
                role = _event_role(text[:match.start()], text[match.end():])
                prefix = text[:match.start()]
                relation = 'within'
                for pattern, value in (
                    (r'\b(?:не раньше|не ранее|начиная с|с)\s*$', 'on_or_after'),
                    (r'\b(?:не позднее|не позже|не после|до)\s*$', 'on_or_before'),
                    (r'\b(?:после|позже)\s*$', 'after'),
                    (r'\b(?:раньше|ранее)\s*$', 'before'),
                ):
                    if re.search(pattern, prefix, re.I):
                        relation = value
                        break
                result.append((match.start(), EventPeriod(first, last, precision, role, source, relation)))
            except ValueError:
                errors.append('Некорректная дата в ' + source)
    return tuple(period for _, period in sorted(result)), tuple(dict.fromkeys(errors))


def query_periods(query: Query) -> tuple[tuple[EventPeriod, ...], tuple[str, ...]]:
    """Current user dates take precedence; history supplies missing event details."""
    from legal_history import refers_to_previous

    current, errors = _event_periods(query.question, 'question')
    if query.event_date is not None:
        current = (EventPeriod(query.event_date, query.event_date, 'day', 'event', 'event_date'),) + tuple(
            p for p in current if p.role in {'specification', 'delivery', 'issue', 'reference'})
    users = [m.content for m in query.history if m.role is MessageRole.USER]
    current_numbers = document_numbers(query.question)
    previous_numbers = next((document_numbers(t) for t in reversed(users) if document_numbers(t)), frozenset())
    same_context = (refers_to_previous(query.question)
                    and (not current_numbers or bool(current_numbers & previous_numbers)))
    if same_context:
        for text in reversed(users):
            previous, previous_errors = _event_periods(text, 'history.user')
            if previous:
                if not current and not errors:
                    return previous, previous_errors
                if not any(p.role == 'specification' for p in current):
                    current += tuple(p for p in previous if p.role == 'specification')
                break
    return current, errors


def _period_bounds(period: EventPeriod) -> tuple[date | None, date | None]:
    """Conservative possible event bounds; 'до' does not assert inclusion."""
    try:
        if period.relation == 'after':
            return period.last_day + timedelta(days=1), None
        if period.relation == 'on_or_after':
            return period.first_day, None
        if period.relation == 'before':
            return None, period.first_day - timedelta(days=1)
        if period.relation == 'on_or_before':
            return None, period.last_day
    except OverflowError:
        return None, None
    return period.first_day, period.last_day


def _period_state(document: Document, period: EventPeriod) -> str:
    if document.kind is DocumentKind.LAW:
        return 'snapshot_does_not_establish_validity'
    if period.role in {'reference', 'issue', 'negated_date'}:
        return 'date_is_not_the_event'
    first, last = _period_bounds(period)
    if document.valid_from and last and last < document.valid_from:
        return 'not_yet_effective'
    if document.valid_to and first and first >= document.valid_to:
        return 'no_longer_effective'
    if ((document.valid_from and (first is None or first < document.valid_from))
            or (document.valid_to and (last is None or last >= document.valid_to))):
        return 'period_crosses_change'
    edition = _date_in(r'Редакция от\s+' + _VALUE, document.version_label or '')
    if edition and (first is None or first < edition):
        return 'before_available_edition' if last and last < edition else 'period_crosses_available_edition'
    if document.valid_from or (edition and document.valid_to):
        return 'candidate_subject_to_conditions'
    return 'validity_not_established'


def _specification_condition(document: Document, periods: tuple[EventPeriod, ...]) -> dict | None:
    match = re.search(r'спецификаци[^\n]*?подписан\w*\s+(?P<operator>после|с)\s+' + _VALUE,
                      _matching_text(document.applicability or ''), re.I)
    if not match:
        return None
    boundary = _parse_date(match['date'])
    if boundary is None:
        return None
    operator = 'gt' if match['operator'].casefold() == 'после' else 'ge'
    specs = [(i, p) for i, p in enumerate(periods) if p.role == 'specification']
    states = []
    for index, period in specs:
        first, last = _period_bounds(period)
        met = first is not None and (first > boundary if operator == 'gt' else first >= boundary)
        not_met = last is not None and (last <= boundary if operator == 'gt' else last < boundary)
        states.append({'period_index': index, 'state': 'met' if met else 'not_met' if not_met else 'needs_precise_date'})
    return {'field': 'specification_signed_at', 'operator': operator, 'boundary': boundary.isoformat(),
            'state': 'evaluated' if specs else 'requires_specification_date', 'period_states': states}


def temporal_context(query: Query, documents: tuple[Document, ...]) -> dict:
    """Assess selected metadata only; retain source text and comparative evidence.

    These decisions guide generation and verification. They are not new evidence
    and never establish the applicability of a whole law from its snapshot date.
    """
    periods, errors = query_periods(query)
    states = []
    preferred = []
    for document in documents:
        states.append({'document_id': document.document_id,
                       'period_states': [_period_state(document, p) for p in periods],
                       'specification_condition': _specification_condition(document, periods)})
    for index, period in enumerate(periods):
        families = {}
        for document, state in zip(documents, states):
            family = _regulation_name(document)
            if family and state['period_states'][index] == 'candidate_subject_to_conditions':
                families.setdefault(family, []).append(document.document_id)
        preferred.extend({'period_index': index, 'document_id': ids[0]}
                         for ids in families.values() if len(ids) == 1)
    return {'periods': [p.to_dict() for p in periods], 'date_uncertainties': list(errors),
            'document_states': states, 'preferred_company_editions': preferred}
