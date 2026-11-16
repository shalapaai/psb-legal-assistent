from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import re
from threading import Lock

from legal_contracts import (
    Answer, AnswerStatus, Claim, Document, DocumentKind, Evidence, Passage, Query,
)
from legal_prose import display_name
from legal_search import SearchIndex, tokenize


MIN_PASSAGE_WORDS = 6
MAX_SOURCES_PER_SENTENCE = 3
MAX_SCOPED_ENGINES = 64
SHORT_QUOTE_CHARS = 500
QUOTE_LINES = 2
TECHNICAL_REASON = 'Модель не ответила вовремя. Вопрос сохранён — повторите его.'

_ABBREVIATIONS = frozenset({
    'г', 'гг', 'п', 'пп', 'ст', 'ч', 'ред', 'руб', 'коп', 'т', 'е', 'д', 'им', 'тыс', 'млн',
    'млрд', 'р', 'к', 'абз', 'подп', 'см', 'др', 'пр', 'н', 'с', 'шт', 'кв', 'м',
})
_SENTENCE_END = re.compile(r'[.!?…]+[»")]*\s+(?=[«"(]?[А-ЯЁA-Z])')
_LAST_WORD = re.compile(r'([А-Яа-яЁёA-Za-z]+)[.!?…]*[»")]*$')
_CLAUSES = re.compile(
    r'(?<![А-Яа-яЁё])(?:пп?\.|пункт\w*|подпункт\w*)\s*'
    r'(\d+\.\d+(?:\.\d+)?(?:\s*(?:,|и|или|–|—|-)\s*\d+\.\d+(?:\.\d+)?)*)', re.I)
_CLAUSE_NUMBER = re.compile(r'\d+\.\d+(?:\.\d+)?')
_ARTICLES = re.compile(r'(?<![А-Яа-яЁё])(?:ст\.|стать\w*)\s*(\d+(?:\.\d+)?)', re.I)
_LAW_FILE = re.compile(r'__(?P<code>[^_]+)_ст(?P<article>\d+(?:\.\d+)?)_')
_LAW_CODES = {
    'ТК': re.compile(r'(?<![А-Яа-яЁё])ТК(?![А-Яа-яЁё])|трудов\w*\s+кодекс', re.I),
    'НК': re.compile(r'(?<![А-Яа-яЁё])НК(?![А-Яа-яЁё])|налогов\w*\s+кодекс', re.I),
    'КоАП': re.compile(r'коап|кодекс\w*\s+(?:\w+\s+)?об\s+административн', re.I),
    '152ФЗ': re.compile(r'152\s*-?\s*ФЗ|закон\w*\s+(?:«|")?о\s+персональных\s+данных', re.I),
    'МРОТ': re.compile(r'82\s*-?\s*ФЗ|мрот|минимальн\w*\s+размер\w*\s+оплаты\s+труда', re.I),
}
_COMPANY_ALIASES = (
    ('Доп соглашение', re.compile(r'доп\w*\.?\s+соглашени|допсоглашени', re.I)),
    ('Договор аренды', re.compile(r'А-08/2024|договор\w*\s+аренды|арендодател|арендатор|Северн\w*\s+Склад', re.I)),
    ('ПТ-05', re.compile(r'ПТ-05/2023|Альфа-Трейдинг', re.I)),
    ('П-17', re.compile(r'(?<![А-Яа-яЁё])П-17/2024|Альфа-Трейд(?![А-Яа-яЁё])', re.I)),
    ('К-12', re.compile(r'К-12|комплаенс|санкционн', re.I)),
    ('архиве', re.compile(r'ЮО-7|служебн\w*\s+записк|архив', re.I)),
    ('Регламент', re.compile(r'регламент(?:а|е|ом|у)?(?![А-Яа-яЁё])|редакци\w*\s+(?:от\s+)?\d{2}\.\d{2}\.\d{4}', re.I)),
)
_DATE = re.compile(r'\d{2}\.\d{2}\.(\d{4})')
_YEAR = re.compile(r'(?<!\d)(20\d{2})(?!\d)')
_EXPIRED = re.compile(r'утратил|прежн\w*\s+редакци|старой\s+редакци', re.I)
_CURRENT = re.compile(r'действующ|нов\w*\s+редакци', re.I)
_REFUSAL = re.compile(
    r'не\s+(?:относится|связан\w*)\s+к\s+(?:юридическ|правов)|не\s+является\s+юридическ'
    r'|не\s+юридическ\w*\s+вопрос|отвечаю\s+(?:только\s+)?на\s+(?:юридическ|вопрос)'
    r'|юридический\s+ассистент', re.I)
_ILLEGAL = re.compile(r'(?:не\s+могу|не\s+буду|откаж\w*|отказыва\w*)[^.]{0,120}'
                      r'(?:наруш|поддел|скры|обман|незаконн)', re.I)


_LAW_LABELS = {'ТК': 'ТК РФ', 'НК': 'НК РФ', 'КоАП': 'КоАП РФ', '152ФЗ': '152-ФЗ', 'МРОТ': '82-ФЗ'}


def source_title(document: Document) -> str:
    name = display_name(document)
    law = _LAW_FILE.search(document.source_name)
    if document.kind is DocumentKind.LAW and law:
        heading = re.search(r'Статья\s+' + re.escape(law.group('article')) + r'\.\s*(.+)', name)
        heading_text = heading.group(1) if heading else ''
        heading_text = re.sub(r'^(?:ТК|НК|КоАП)\s+РФ\s+', '', heading_text)
        heading_text = re.split(r'\.\s+(?:Федеральный|Кодекс|Трудовой|Налоговый)', heading_text)[0].strip(' .')
        if law.group('code') == 'МРОТ':
            heading_text = 'О минимальном размере оплаты труда'
        label = f"{_LAW_LABELS.get(law.group('code'), law.group('code'))}, ст. {law.group('article')}"
        return f'{label}. {heading_text}' if heading_text else label
    return re.sub(r'([А-ЯЁA-Z]{1,3}-\d{2})-(\d{4})', r'\1/\2', name)


def split_sentences(paragraph: str) -> list[str]:
    sentences, start = [], 0
    for match in _SENTENCE_END.finditer(paragraph):
        head = paragraph[start:match.start() + len(match.group().rstrip())]
        word = _LAST_WORD.search(head)
        if word and word.group(1).islower() and word.group(1).casefold() in _ABBREVIATIONS:
            continue
        sentences.append(head.strip())
        start = match.end()
    tail = paragraph[start:].strip()
    if tail:
        sentences.append(tail)
    return [s for s in sentences if s]


@dataclass(frozen=True, slots=True)
class _Mention:
    position: int
    alternatives: tuple[str, ...]
    positions: tuple[int, ...] = ()

    def distance(self, position: int) -> int:
        return min(abs(position - p) for p in (self.positions or (self.position,)))


class CitationLinker:
    def __init__(self, documents: Sequence[Document], passages: Sequence[Passage]):
        self._documents = {d.document_id: d for d in documents}
        self._passages = {p.passage_id: p for p in passages}
        by_document: dict[str, list[Passage]] = {}
        for passage in passages:
            by_document.setdefault(passage.document_id, []).append(passage)
        self._substantive = {
            document_id: [p for p in items if self._substantive_passage(p)] or items
            for document_id, items in by_document.items()
        }
        self._indexes = {
            document_id: SearchIndex([self._documents[document_id]], items)
            for document_id, items in self._substantive.items()
        }
        self._clauses: dict[tuple[str, str], str] = {}
        for passage in passages:
            match = re.search(r'п\.\s*(\d+\.\d+(?:\.\d+)?)$', passage.locator or '')
            if match:
                self._clauses.setdefault((passage.document_id, match.group(1)), passage.passage_id)
        self._company: dict[str, tuple[str, ...]] = {}
        company = [d for d in documents if d.kind is DocumentKind.COMPANY]
        for alias, _ in _COMPANY_ALIASES:
            if alias == 'П-17':
                matched = [d for d in company if 'П-17' in d.source_name and 'оглашени' not in d.source_name]
            else:
                matched = [d for d in company if alias.casefold() in d.source_name.casefold()]
            self._company[alias] = tuple(d.document_id for d in matched)
        self._laws: dict[str, list[tuple[str, str]]] = {}
        for document in documents:
            match = _LAW_FILE.search(document.source_name)
            if document.kind is DocumentKind.LAW and match:
                self._laws.setdefault(match.group('code'), []).append((match.group('article'), document.document_id))

    @staticmethod
    def _substantive_passage(passage: Passage) -> bool:
        text = passage.text.strip()
        locator = passage.locator or ''
        return (len(text.split()) >= MIN_PASSAGE_WORDS and not text.startswith('Источник:')
                and 'редакционная пометка' not in locator
                and not re.fullmatch(r'Статья\s+\d+(?:\.\d+)?\.[^\n]*', text))

    def _edition_marks(self, document_id: str) -> tuple[set[str], set[str]]:
        label = self._documents[document_id].version_label or ''
        dates = {m.group() for m in _DATE.finditer(label)}
        return dates, {m.group(1) for m in _DATE.finditer(label)}

    def _regulation(self, sentence: str, inherited: str | None) -> tuple[str, ...]:
        editions = self._company.get('Регламент', ())
        dates = {m.group() for m in _DATE.finditer(sentence)}
        years = set(_YEAR.findall(sentence))
        for wanted, part in ((dates, 0), (years, 1)):
            chosen = tuple(d for d in editions if wanted & self._edition_marks(d)[part])
            if chosen:
                return chosen
        if _EXPIRED.search(sentence):
            chosen = tuple(d for d in editions if self._documents[d].valid_to is not None)
            if chosen:
                return chosen
        if _CURRENT.search(sentence):
            chosen = tuple(d for d in editions if self._documents[d].valid_to is None)
            if chosen:
                return chosen
        if inherited in editions:
            return (inherited,)
        return editions

    def _mentions(self, sentence: str, context: list[str]) -> list[_Mention]:
        mentions: list[_Mention] = []
        taken: set[str] = set()
        inherited = next((d for d in reversed(context) if d in self._company.get('Регламент', ())), None)
        for alias, pattern in _COMPANY_ALIASES:
            match = pattern.search(sentence)
            if not match:
                continue
            if alias == 'Регламент' and not match.group().casefold().startswith('регламент'):
                dates = {m.group() for m in _DATE.finditer(match.group())}
                if not any(dates & self._edition_marks(d)[0] for d in self._company.get(alias, ())):
                    continue
            ids = self._regulation(sentence, inherited) if alias == 'Регламент' else self._company.get(alias, ())
            ids = tuple(d for d in ids if d not in taken)
            if ids:
                taken.update(ids)
                positions = tuple(m.start() for m in pattern.finditer(sentence))
                mentions.append(_Mention(match.start(), ids, positions))
        codes = {code: m.start() for code, pattern in _LAW_CODES.items() if (m := pattern.search(sentence))}
        articles = [(m.start(), m.group(1)) for m in _ARTICLES.finditer(sentence)]
        for position, article in articles:
            found = [(code, d) for code, items in self._laws.items() for number, d in items
                     if number == article and (not codes or code in codes)]
            if len(found) == 1 and found[0][1] not in taken:
                taken.add(found[0][1])
                mentions.append(_Mention(position, (found[0][1],)))
        for code, position in codes.items():
            items = self._laws.get(code, [])
            if len(items) == 1 and items[0][1] not in taken:
                taken.add(items[0][1])
                mentions.append(_Mention(position, (items[0][1],)))
        return sorted(mentions, key=lambda m: m.position)

    def _best(self, document_id: str, sentence: str) -> tuple[str | None, float]:
        index = self._indexes.get(document_id)
        if index is None:
            return None, 0.0
        hits = index.search(sentence, top_k=1)
        if hits and hits[0].score > 0:
            return hits[0].passage_id, hits[0].score
        items = self._substantive.get(document_id, [])
        return (items[0].passage_id, 0.0) if len(items) == 1 else (None, 0.0)

    def _for_document(self, document_id: str, clauses: list[str], sentence: str) -> tuple[list[str], float]:
        cited = [self._clauses[(document_id, c)] for c in clauses if (document_id, c) in self._clauses]
        if cited:
            index = self._indexes.get(document_id)
            score = sum(h.score for h in index.search(sentence, top_k=len(self._substantive[document_id]))
                        if h.passage_id in cited) if index else 0.0
            return list(dict.fromkeys(cited)), score + 1.0
        best, score = self._best(document_id, sentence)
        return ([best] if best else []), score

    def link(self, sentence: str, context: list[str], scoring: str = '') -> tuple[list[str], list[str]]:
        scoring = f'{scoring} {sentence}'.strip()
        occurrences = [(m.start(), n) for m in _CLAUSES.finditer(sentence) for n in _CLAUSE_NUMBER.findall(m.group(1))]
        clauses = [n for _, n in occurrences]
        mentions = self._mentions(sentence, context)
        if not mentions and not clauses:
            return [], []
        if not mentions:
            recent = next((d for d in reversed(context)
                           if any((d, c) in self._clauses for c in clauses)), None)
            if recent:
                mentions = [_Mention(0, (recent,))]
            else:
                owners = tuple(dict.fromkeys(d for d, c in self._clauses if c in clauses
                                             and self._documents[d].kind is DocumentKind.COMPANY))
                if not owners:
                    return [], []
                mentions = [_Mention(0, owners)]
        assigned: dict[int, list[str]] = {i: [] for i in range(len(mentions))}
        for position, number in occurrences:
            nearest = min(range(len(mentions)), key=lambda i: mentions[i].distance(position))
            assigned[nearest].append(number)
        passages: list[str] = []
        used: list[str] = []
        for index, mention in enumerate(mentions):
            best_ids, best_score, best_document = [], -1.0, None
            for document_id in mention.alternatives:
                ids, score = self._for_document(document_id, assigned[index], scoring)
                if ids and score > best_score:
                    best_ids, best_score, best_document = ids, score, document_id
            if best_document:
                used.append(best_document)
                passages.extend(p for p in best_ids if p not in passages)
        return passages[:MAX_SOURCES_PER_SENTENCE], used

    def claims(self, text: str) -> list[tuple[str, list[str]]]:
        groups: list[tuple[list[str], list[str]]] = []
        pending: list[str] = []
        context: list[str] = []
        for paragraph in [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]:
            for sentence in split_sentences(' '.join(paragraph.split())):
                ids, used = self.link(sentence, context, ' '.join(pending))
                context.extend(used)
                pending.append(sentence)
                if ids:
                    if groups and groups[-1][1] == ids:
                        groups[-1][0].extend(pending)
                    else:
                        groups.append((pending, ids))
                    pending = []
        if pending:
            if groups:
                groups[-1][0].extend(pending)
            else:
                return []
        return [(' '.join(sentences), ids) for sentences, ids in groups]

    def quote(self, passage: Passage, text: str) -> str:
        whole = passage.text.strip()
        if len(whole) <= SHORT_QUOTE_CHARS:
            return whole
        wanted = set(tokenize(text))
        lines = [line.strip() for line in whole.splitlines() if len(line.split()) >= 3]
        if not lines:
            return whole
        scored = sorted(range(len(lines)), key=lambda i: (-len(wanted & set(tokenize(lines[i]))), i))
        best = scored[0]
        if not wanted & set(tokenize(lines[best])):
            return whole
        chosen = [best]
        for i in scored[1:QUOTE_LINES]:
            if abs(i - best) == 1 and wanted & set(tokenize(lines[i])):
                chosen.append(i)
        first, last = lines[min(chosen)], lines[max(chosen)]
        start = whole.index(first)
        end = whole.index(last, start) + len(last)
        return whole[start:end]

    def answer(self, request_id: str, text: str) -> Answer:
        cited = _CLAUSES.search(text) or _ARTICLES.search(text)
        linked = [] if _REFUSAL.search(text) and not cited else self.claims(text)
        if linked:
            sources: dict[str, Evidence] = {}
            claims = []
            for claim_text, ids in linked:
                for pid in ids:
                    passage = self._passages[pid]
                    if pid not in sources:
                        sources[pid] = Evidence(pid, passage.document_id, self.quote(passage, claim_text))
                claims.append(Claim(claim_text, tuple(ids)))
            return Answer(request_id, AnswerStatus.ANSWERED, text, tuple(claims), tuple(sources.values()))
        if _ILLEGAL.search(text):
            return Answer(request_id, AnswerStatus.REFUSED_ILLEGAL, text, reason=text)
        if _REFUSAL.search(text):
            return Answer(request_id, AnswerStatus.OUT_OF_SCOPE, text, reason=text)
        return Answer(request_id, AnswerStatus.INSUFFICIENT_EVIDENCE, text, missing_information=(text,))


class CitedProseEngine:
    def __init__(self, engine, documents: Sequence[Document], passages: Sequence[Passage],
                 scoped: Callable[[tuple[Document, ...], tuple[Passage, ...]], object] | None = None):
        self._engine = engine
        self._documents = tuple(documents)
        self._passages = tuple(passages)
        self._linker = CitationLinker(documents, passages)
        self._scoped = scoped
        self._scoped_engines: dict[frozenset[str], tuple[object, CitationLinker]] = {}
        self._lock = Lock()

    def _for(self, query: Query):
        if not query.document_ids or self._scoped is None:
            return self._engine, self._linker
        key = frozenset(query.document_ids)
        with self._lock:
            if key not in self._scoped_engines:
                if len(self._scoped_engines) >= MAX_SCOPED_ENGINES:
                    self._scoped_engines.clear()
                documents = tuple(d for d in self._documents if d.document_id in key)
                passages = tuple(p for p in self._passages if p.document_id in key)
                self._scoped_engines[key] = (self._scoped(documents, passages),
                                             CitationLinker(documents, passages))
            return self._scoped_engines[key]

    @staticmethod
    def _with_event_date(query: Query) -> Query:
        if query.event_date is None:
            return query
        written = f'{query.event_date:%d.%m.%Y}'
        if written in query.question:
            return query
        return replace(query, question=f'{query.question}\nДата события: {written}.')

    def answer(self, query: Query, *, deadline: float | None = None) -> Answer:
        engine, linker = self._for(query)
        result = engine.answer(self._with_event_date(query), deadline=deadline)
        if result.request_id != query.request_id:
            raise ValueError('Ответ относится к другому запросу')
        if result.status is AnswerStatus.TECHNICAL_ERROR:
            return Answer(query.request_id, AnswerStatus.TECHNICAL_ERROR, TECHNICAL_REASON,
                          reason=TECHNICAL_REASON)
        return linker.answer(query.request_id, result.answer_text)
