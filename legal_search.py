"""Reusable BM25 baseline and explicitly enabled vector-candidate experiment."""

import argparse
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
import json
import math
import re

from legal_contracts import Contract, Document, Passage, require_unique
from legal_cache import snapshot_key
from legal_chunks import CHUNKING_VERSION

_DASHES = str.maketrans({c: '-' for c in '‐‑‒–—−'})
_WORD = re.compile(r'[^\W_]+(?:[.,]\d+)*', re.UNICODE)
_NUMBER = re.compile(r'(?<![\w])([а-яa-z]{1,8})\s*-\s*(\d{1,6})\s*[/\-]\s*(\d{4})(?!\d)')


def _normalize(text: str) -> str:
    return text.casefold().replace('ё', 'е').translate(_DASHES)


def tokenize(text: str) -> tuple[str, ...]:
    """Search normalization only; source text and offsets remain unchanged."""
    words = _WORD.findall(_normalize(text))
    # Prefix features recover common Russian inflections without modifying originals.
    return tuple(term for word in words for term in
                 ((word, '~' + word[:5]) if len(word) >= 6 and word.isalpha() else (word,)))


def document_numbers(text: str) -> frozenset[str]:
    return frozenset(f'{prefix}-{number}/{year}' for prefix, number, year in
                     _NUMBER.findall(_normalize(text).replace('_', ' ')))


@dataclass(frozen=True, slots=True)
class SearchHit(Contract):
    passage_id: str
    document_id: str
    score: float
    exact_document_number: bool


class SearchIndex:
    """Build once at startup and reuse for all queries; no mutable query state.

    Ranking: exact document-number match first, then BM25 descending, then
    passage_id ascending. score is raw BM25, not a probability or legal verdict.
    Number matches are candidates, not a filter: linked amendments can share
    a number, and other relevant documents are retained for later retrieval.
    """

    def __init__(self, documents: Iterable[Document], passages: Iterable[Passage]):
        documents = tuple(documents)
        passages = tuple(passages)
        require_unique(tuple(d.document_id for d in documents), 'documents')
        require_unique(tuple(p.passage_id for p in passages), 'passages')
        self._documents = {d.document_id: d for d in documents}
        self._passages = {p.passage_id: p for p in passages}
        self._postings = defaultdict(list)
        self._number_postings = defaultdict(set)
        self._lengths = {}
        # Source identity is constant for every passage of a document. Keep this
        # constructor-local: no persistent index or shared mutable query cache.
        identities = {}
        for p in passages:
            if p.document_id not in self._documents:
                raise ValueError('Фрагмент ссылается на неизвестный документ')
            d = self._documents[p.document_id]
            p.validate_in(d)
            if p.document_id not in identities:
                identity = d.title + ' ' + d.source_name
                identities[p.document_id] = (tokenize(identity), document_numbers(identity))
            header_terms, numbers = identities[p.document_id]
            # The original fields are whitespace-separated, so concatenating
            # their token sequences preserves frequencies and insertion order.
            terms = header_terms + tokenize(' '.join((p.locator or '', p.text)))
            self._lengths[p.passage_id] = len(terms)
            for term, frequency in Counter(terms).items():
                self._postings[term].append((p.passage_id, frequency))
            # Only source identity/header, never numbers mentioned in body clauses.
            for number in numbers:
                self._number_postings[number].add(p.passage_id)
        self._count = len(passages)
        self._average_length = sum(self._lengths.values()) / self._count if self._count else 1
        self._average_length = self._average_length or 1
        self._idf = {
            term: math.log1p((self._count - len(postings) + 0.5) / (len(postings) + 0.5))
            for term, postings in self._postings.items()
        }
        self.cache_namespace = snapshot_key(documents, passages, chunking=CHUNKING_VERSION,
                                            models={'retrieval': 'bm25-prefix-v1'})

    def passage(self, passage_id: str) -> Passage:
        return self._passages[passage_id]

    def document(self, document_id: str) -> Document:
        return self._documents[document_id]

    def search(self, query: str, *, top_k: int = 4) -> tuple[SearchHit, ...]:
        if not isinstance(query, str):
            raise TypeError('Вопрос должен быть строкой')
        if type(top_k) is not int or top_k <= 0:
            raise ValueError('top_k должен быть положительным целым')
        scores = defaultdict(float)
        for term in sorted(set(tokenize(query))):
            for pid, frequency in self._postings.get(term, ()):
                length = self._lengths[pid]
                denominator = frequency + 1.5 * (0.25 + 0.75 * length / self._average_length)
                scores[pid] += self._idf[term] * frequency * 2.5 / denominator
        exact = set()
        for number in document_numbers(query):
            exact.update(self._number_postings.get(number, ()))
        candidates = set(scores) | exact
        ordered = sorted(candidates, key=lambda pid: (pid not in exact, -scores[pid], pid))
        return tuple(SearchHit(pid, self._passages[pid].document_id, scores[pid], pid in exact)
                     for pid in ordered[:top_k])


class EmbeddingSearchIndex:
    """Explicit vector-candidate experiment with exact BM25 fallback; no fusion."""

    def __init__(self, documents, passages, client, **limits):
        from legal_embeddings import EmbeddingIndex

        documents, passages = tuple(documents), tuple(passages)
        self.baseline = SearchIndex(documents, passages)
        self.embeddings = EmbeddingIndex(documents, passages, client, **limits)

    def passage(self, passage_id):
        return self.baseline.passage(passage_id)

    def document(self, document_id):
        return self.baseline.document(document_id)

    def search(self, query, *, top_k=4, deadline=None):
        # Validate input in the same way even if the optional API is unavailable.
        baseline = self.baseline.search(query, top_k=top_k)
        hits = self.embeddings.search(query, top_k=top_k, deadline=deadline)
        if hits is None:
            return baseline
        numbers = document_numbers(query)
        return tuple(SearchHit(pid, self.passage(pid).document_id, score,
                     bool(numbers & document_numbers(self.document(self.passage(pid).document_id).title
                                                     + ' ' + self.document(self.passage(pid).document_id).source_name)))
                     for pid, score in hits)


class HybridSearchIndex(EmbeddingSearchIndex):
    """Fixed reciprocal-rank fusion, with exact document identity ahead of scores.

    BM25 scores and cosine values have different scales: fuse rank positions,
    not raw numbers. Parameters are fixed before the development-set comparison.
    An unavailable vector branch returns original BM25 hits and scores exactly.
    """

    def search(self, query, *, top_k=4, deadline=None):
        if not isinstance(query, str):
            raise TypeError('Вопрос должен быть строкой')
        if type(top_k) is not int or top_k <= 0:
            raise ValueError('top_k должен быть положительным целым')
        pool = max(20, top_k * 4)
        lexical = self.baseline.search(query, top_k=pool)
        vectors = self.embeddings.search(query, top_k=pool, deadline=deadline)
        if vectors is None:
            return lexical[:top_k]
        scores = {}
        for ranked in (tuple(h.passage_id for h in lexical), tuple(pid for pid, _ in vectors)):
            for rank, pid in enumerate(ranked, 1):
                scores[pid] = scores.get(pid, 0.0) + 1.0 / (60 + rank)
        numbers = document_numbers(query)
        exact = {}
        for pid in scores:
            document = self.document(self.passage(pid).document_id)
            exact[pid] = bool(numbers & document_numbers(document.title + ' ' + document.source_name))
        ordered = sorted(scores, key=lambda pid: (not exact[pid], -scores[pid], pid))
        return tuple(SearchHit(pid, self.passage(pid).document_id, scores[pid], exact[pid])
                     for pid in ordered[:top_k])


def main(argv: list[str] | None = None) -> int:
    from legal_chunks import chunk_documents
    from legal_loader import CorpusError, load_corpus

    parser = argparse.ArgumentParser(description='Локальный BM25-поиск без модели и БД')
    parser.add_argument('--data-dir')
    parser.add_argument('--query', action='append', required=True)
    parser.add_argument('--top-k', type=int, default=4)
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus(args.data_dir)
        index = SearchIndex(corpus.documents, chunk_documents(corpus.documents))
        output = []
        for query in args.query:
            hits = index.search(query, top_k=args.top_k)
            output.append({'query': query, 'hits': [hit.to_dict() | {
                'source_name': index.document(hit.document_id).source_name,
                'text': index.passage(hit.passage_id).text,
                'locator': index.passage(hit.passage_id).locator,
            } for hit in hits]})
    except (CorpusError, ValueError) as exc:
        parser.exit(2, str(exc) + '\n')
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
