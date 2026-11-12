"""Deterministic contract identity and conservative counterparty disambiguation."""

from dataclasses import dataclass
import re
from collections.abc import Sequence

from legal_contracts import Document, DocumentKind, MessageRole, Query
from legal_search import document_numbers
from legal_history import refers_to_previous

_PARTY = re.compile(r'\b(?:ООО|ПАО|АО|ОАО|ЗАО)\s*[«"“]([^»"”]+)[»"”]', re.I)
_DASHES = str.maketrans({c: '-' for c in '‐‑‒–—−'})


def _words(text: str) -> tuple[str, ...]:
    words = re.findall(r'[а-яa-z0-9]+', text.casefold().replace('ё', 'е').translate(_DASHES))
    result = []
    for word in words:
        for ending in ('ого', 'ому', 'ыми', 'ами', 'ый', 'ий', 'ой', 'ым', 'им', 'ом', 'ам', 'ах', 'а', 'у', 'е', 'ы', 'и'):
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                word = word[:-len(ending)]
                break
        result.append(word)
    return tuple(result)


def _contains(words: tuple[str, ...], name: tuple[str, ...]) -> bool:
    return any(words[i:i + len(name)] == name for i in range(len(words) - len(name) + 1))


@dataclass(frozen=True, slots=True)
class ContractIdentity:
    document_id: str
    numbers: frozenset[str]
    party_names: tuple[str, ...]
    title: str


@dataclass(frozen=True, slots=True)
class IdentityMatch:
    status: str
    document_ids: tuple[str, ...] = ()
    candidates: tuple[ContractIdentity, ...] = ()


class DocumentIdentityIndex:
    def __init__(self, documents: Sequence[Document]):
        self._documents = tuple(documents)
        identities = []
        for document in documents:
            header = document.text.splitlines()[0].strip()
            if document.kind is not DocumentKind.COMPANY or not header.casefold().startswith('договор'):
                continue
            preamble = re.split(r'(?m)^\s*1[.)]\s', document.text, maxsplit=1)[0]
            names = tuple(dict.fromkeys(_PARTY.findall(preamble)))
            identity_text = header + ' ' + document.source_name
            numbers = document_numbers(identity_text)
            if not numbers:
                short = re.findall(
                    r'(?<!\w)([а-яa-z]{1,8})\s*-\s*(\d{1,6})(?!\d|\s*[/\-]\s*\d{4})',
                    identity_text.casefold().translate(_DASHES).replace('_', ' '))
                numbers = frozenset(f'{prefix}-{number}' for prefix, number in short)
            identities.append(ContractIdentity(document.document_id,
                numbers, names, document.title))
        self.identities = tuple(sorted(identities, key=lambda item: item.document_id))

    def resolve(self, text: str, allowed_ids: tuple[str, ...] = ()) -> IdentityMatch:
        identities = self.identities
        numbers = document_numbers(text)
        short = re.findall(
            r'(?<!\w)([а-яa-z]{1,8})\s*-\s*(\d{1,6})(?!\d|\s*[/\-]\s*\d{4})',
            text.casefold().translate(_DASHES))
        for prefix, number in short:
            key = f'{prefix}-{number}/'
            matches = tuple(i for i in identities if any(
                n == key[:-1] or n.startswith(key) for n in i.numbers))
            if allowed_ids and matches:
                allowed_numbers = set().union(*(document_numbers(d.title + ' ' + d.source_name)
                    for d in self._documents if d.document_id in allowed_ids))
                scoped = tuple(i for i in matches if i.document_id in allowed_ids
                               or i.numbers & allowed_numbers)
                if not scoped:
                    return IdentityMatch('conflict', candidates=matches)
                matches = scoped
            specified = tuple(i for i in matches if i.numbers & numbers)
            if specified:
                matches = specified
            if len(matches) > 1:
                return IdentityMatch('ambiguous', candidates=matches)
            if matches:
                numbers |= matches[0].numbers
        words = _words(text)
        counterparties = {i.party_names[0] for i in identities if i.party_names}
        exact_names = {name for identity in identities for name in identity.party_names
                       if name in counterparties
                       if _contains(words, _words(name))}
        exact = tuple(i for i in identities if set(i.party_names) & exact_names)
        numbered = tuple(i for i in identities if i.numbers & numbers)
        partial = tuple(i for i in identities if any(
            name in counterparties and len(_words(name)) > 1 and _words(name)[0] in words for name in i.party_names))
        if numbered and exact and not {i.document_id for i in numbered} & {i.document_id for i in exact}:
            return IdentityMatch('conflict', candidates=tuple(dict.fromkeys(numbered + exact)))
        if allowed_ids:
            allowed_numbers = set().union(*(document_numbers(d.title + ' ' + d.source_name)
                for d in self._documents if d.document_id in allowed_ids))
            eligible = {i.document_id for i in identities
                        if i.document_id in allowed_ids or i.numbers & allowed_numbers}
            recognized = numbered or exact or partial
            if recognized and not any(i.document_id in eligible for i in recognized):
                return IdentityMatch('conflict', candidates=recognized)
            numbered = tuple(i for i in numbered if i.document_id in eligible)
            exact = tuple(i for i in exact if i.document_id in eligible)
            partial = tuple(i for i in partial if i.document_id in eligible)
        if numbered:
            chosen = numbered
        elif (numbers or (short and re.search(
                r'\bдоговор\w*\s*(?:№\s*)?[а-яa-z]{1,8}\s*-\s*\d+',
                text.casefold().translate(_DASHES)))) and re.search(r'договор', text, re.I) and not numbered:
            return IdentityMatch('unknown_number')
        elif exact:
            chosen = exact
            if len(chosen) > 1 and len(exact_names) == 1:
                return IdentityMatch('ambiguous', candidates=chosen)
        elif len(partial) > 1:
            return IdentityMatch('ambiguous', candidates=partial)
        elif partial:
            chosen = partial
        else:
            return IdentityMatch('unmatched')
        selected = {i.document_id for i in chosen}
        family_numbers = set().union(*(i.numbers for i in chosen))
        selected.update(d.document_id for d in self._documents
                        if document_numbers(d.title + ' ' + d.source_name) & family_numbers
                        and (not allowed_ids or d.document_id in allowed_ids))
        if allowed_ids:
            selected.intersection_update(allowed_ids)
        return IdentityMatch('exact', tuple(sorted(selected)), chosen)

    def resolve_query(self, query: Query) -> IdentityMatch:
        result = self.resolve(query.question, query.document_ids)
        if result.status != 'unmatched' or not refers_to_previous(query.question):
            return result
        for message in reversed(query.history):
            if message.role is MessageRole.USER:
                result = self.resolve(message.content, query.document_ids)
                if result.status != 'unmatched' or not refers_to_previous(message.content):
                    return result
        return result
