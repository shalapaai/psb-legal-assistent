"""Deterministic lossless paragraph and numbered-clause passages."""

import hashlib
import re
from collections.abc import Iterable

from legal_contracts import Document, Passage, require_unique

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
