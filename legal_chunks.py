"""Deterministic lossless paragraph and numbered-clause passages."""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass

from legal_contracts import Document, DocumentKind, Passage, require_unique

CHUNKING_VERSION = 'lossless-paragraph-numbered-v1'

_HEADING = re.compile(r"^(?:Статья\s+\d+(?:\.\d+)*\.|Раздел\s+\S+|Глава\s+\S+|\d+\.\s+[^\n]+$)")
_NUMBER = re.compile(r"^(\d+(?:\.\d+)*[.)])(?:\s|$)")


def chunk_document(document: Document) -> tuple[Passage, ...]:
    """Preserve every character; split at paragraphs and explicit numbered lines.

    Locator includes the last explicit heading and clause number when present.
    Unnumbered paragraphs never receive an invented part number. Editorial notes
    remain in the source and are labelled only when their wording is explicit.
    """
    lines = list(re.finditer(r"[^\n]*\n|[^\n]+$", document.text))
    boundaries = {0, len(document.text)}
    heading = None
    metadata = {}
    after_blank = False
    for line in lines:
        value = line.group().strip()
        if not value:
            after_blank = True
            continue
        numbered = _NUMBER.match(value)
        is_heading = bool(_HEADING.match(value))
        if after_blank or numbered or is_heading:
            boundaries.add(line.start())
        if is_heading:
            heading = value
        labels = [heading] if heading else []
        if numbered and not is_heading:
            labels.append("п. " + numbered.group(1).rstrip(".)"))
        if re.match(r"^(?:ГАРАНТ:|Примечание|Статья .*изменена|Пункт .*изменен)", value):
            labels.append("редакционная пометка")
        metadata[line.start()] = "; ".join(labels) or None
        after_blank = False
    result = []
    starts = sorted(boundaries)
    for start, end in zip(starts, starts[1:]):
        text = document.text[start:end]
        if not text.strip():
            continue
        first = next((m.start() for m in lines if start <= m.start() < end and m.group().strip()), start)
        identity = f"{document.document_id}\0{start}\0{end}"
        passage = Passage(
            "passage-" + hashlib.sha256(identity.encode()).hexdigest(),
            document.document_id, text, start, end, metadata.get(first),
        )
        passage.validate_in(document)
        result.append(passage)
    return tuple(result)


def chunk_documents(documents: Iterable[Document]) -> tuple[Passage, ...]:
    documents = tuple(documents)
    require_unique(tuple(d.document_id for d in documents), "documents")
    return tuple(p for document in documents for p in chunk_document(document))


_ARTICLE = re.compile(r'^Статья\s+(\d+(?:\.\d+)*)\.\s', re.I)
_CLAUSE = re.compile(r'^(\d+(?:[.\-]\d+)*)\.\s')
_SUBPOINT = re.compile(r'^(\d+(?:[.\-]\d+)*)\)\s')
_LETTER = re.compile(r'^([а-яёa-z])\)\s', re.I)
_EDITORIAL = re.compile(
    r'^(?:ГАРАНТ:|Информация об изменениях:|'
    r'(?:Пункт|Подпункт|Статья)\b.*(?:измен[её]н|дополнен|изложен)|'
    r'Абзац\b.*утратил силу|'
    r'Федеральн\w* закон\w*\b.*(?:внесен|изложен|дополнен|вступающ|измен)|'
    r'Положения\s+(?:подпункт|пункт)\w*\s+\d.*применяются\s+(?:по|до|с)\b)', re.I)


def is_editorial_text(text: str) -> bool:
    """Explicit export/editorial wording only; mixed normative text is retained."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(lines and _EDITORIAL.match(lines[0]) and not any(
        _CLAUSE.match(line) or _SUBPOINT.match(line) for line in lines[1:]))


@dataclass(frozen=True, slots=True)
class LawSection:
    level: int
    number: str | None
    start: int
    end: int
    header_end: int
    intro_end: int
    parent: int | None
    notes: tuple[tuple[int, int], ...]


def law_sections(document: Document) -> tuple[LawSection, ...]:
    """Index source boundaries without changing original passages, IDs or text.

    Dot-numbered clauses, parenthesized subpoints and lettered lists have
    separate levels. Decimal/hyphenated clause numbers remain distinct clauses.
    Explicit editorial notes attach to the following provision, not its sibling.
    """
    if document.kind is not DocumentKind.LAW:
        return ()
    rows = []
    stack = []
    pending = []
    for line in re.finditer(r'[^\n]*\n|[^\n]+$', document.text):
        value = line[0].strip()
        if not value:
            continue
        if _EDITORIAL.match(value):
            pending.append(line.span())
            continue
        matches = (_ARTICLE.match(value), _CLAUSE.match(value),
                   _SUBPOINT.match(value), _LETTER.match(value))
        marker = next(((level, m) for level, m in enumerate(matches) if m), None)
        if marker is None:
            pending.clear()
            continue
        level, match = marker
        if not rows and level:
            rows.append(dict(level=0, number=None, start=0, end=len(document.text),
                             header_end=0, intro_end=None, parent=None, notes=()))
            stack.append(0)
        boundary = pending[0][0] if pending else line.start()
        while stack and rows[stack[-1]]['level'] >= level:
            rows[stack.pop()]['end'] = boundary
        parent = stack[-1] if stack else None
        if parent is not None and rows[parent]['intro_end'] is None:
            rows[parent]['intro_end'] = boundary
        rows.append(dict(level=level, number=match[1], start=line.start(),
                         end=len(document.text), header_end=line.end(), intro_end=None,
                         parent=parent, notes=tuple(pending)))
        stack.append(len(rows) - 1)
        pending.clear()
    for index in stack:
        if pending and rows[index]['level']:
            rows[index]['end'] = pending[0][0]
    for row in rows:
        if row['intro_end'] is None:
            row['intro_end'] = row['end']
    return tuple(LawSection(**row) for row in rows)
