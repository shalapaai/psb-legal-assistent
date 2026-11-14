"""Shared engine boundary with explicit selected context; retrieval comes later."""

from collections.abc import Mapping, Sequence
from typing import Protocol
from dataclasses import dataclass, replace
import re

from legal_contracts import Answer, AnswerStatus, Document, DocumentKind, Passage, Query
from legal_entities import DocumentIdentityIndex
from legal_history import retrieval_text
from legal_render import render_answer
from legal_generation import Completer, generate_answer


class Engine(Protocol):
    def answer(self, query: Query) -> Answer:
        """Answer this request without retaining another request's history."""
        ...


class EngineNotConfigured(RuntimeError):
    """The project skeleton has no connected retrieval/generation pipeline yet."""


def review(query: Query, result: Answer, *, client: Completer,
           documents: Mapping[str, Document], passages: Sequence[Passage],
           deadline: float | None = None, context_notes: Mapping | None = None):
    """Explicit experimental review; ordinary batch/web answer paths do not call it."""
    from legal_critic import review_answer

    return review_answer(query, result, documents, passages, client,
                         deadline=deadline, context_notes=context_notes)


def review_and_repair(query: Query, result: Answer, *, client: Completer,
                      documents: Mapping[str, Document], passages: Sequence[Passage],
                      deadline: float | None = None, context_notes: Mapping | None = None):
    from legal_critic import repair_after_review

    return repair_after_review(query, result, documents, passages, client,
                               deadline=deadline, context_notes=context_notes)


def answer(
    query: Query, *, client: Completer | None = None,
    documents: Mapping[str, Document] | None = None,
    passages: Sequence[Passage] | None = None, deadline: float | None = None,
    context_notes: Mapping | None = None,
) -> Answer:
    """Single boundary for batch/web, with explicitly selected context and client."""
    if not isinstance(query, Query):
        raise TypeError("Ожидается Query")
    if client is None or documents is None or passages is None:
        raise EngineNotConfigured("Передайте клиент и отобранный контекст; автоматический поиск ещё не подключён")
    return generate_answer(query, documents, passages, client, deadline=deadline, context_notes=context_notes)


@dataclass(frozen=True, slots=True)
class RetrievalContext:
    """Selected evidence before generation, or a deterministic clarification."""
    passages: tuple[Passage, ...]
    context_notes: Mapping
    early_answer: Answer | None = None


class RetrievalEngine:
    """Reusable indices for one immutable corpus snapshot.

    Load the updated corpus and construct a new engine to reindex source changes.
    Only deterministic retrieval is memoized; generation always runs afresh.
    """

    def __init__(self, documents: Sequence[Document], passages: Sequence[Passage],
                 client: Completer | None = None, *, top_k: int = 4, embedding_client=None, embedding_deadline=None,
                 embedding_mode: str = 'vector', cache=None, reranker=None):
        from legal_cache import EvidenceCache
        from legal_search import EmbeddingSearchIndex, HybridSearchIndex, SearchIndex, tokenize
        from legal_timeline import build_timeline
        from legal_retrieval import LongArticleIndex

        if type(top_k) is not int or top_k <= 0:
            raise ValueError('top_k должен быть положительным целым')
        if embedding_mode not in ('vector', 'hybrid'):
            raise ValueError('Неизвестный экспериментальный режим поиска')
        self._embedding_search = embedding_client is not None
        optional_index = HybridSearchIndex if embedding_mode == 'hybrid' else EmbeddingSearchIndex
        self._index = (SearchIndex(documents, passages) if embedding_client is None else
                       optional_index(documents, passages, embedding_client, deadline=embedding_deadline))
        self._long_articles = LongArticleIndex(documents, passages)
        laws = [d for d in documents if d.kind is DocumentKind.LAW]
        self._law_index = SearchIndex(laws, [p for p in passages
                                            if p.document_id in {d.document_id for d in laws}])
        self._reranked = False
        if reranker is not None:
            from legal_rerank import RerankedSearch

            self._index = RerankedSearch(self._index, reranker)
            self._law_index = RerankedSearch(self._law_index, reranker)
            self._reranked = self._index.enabled
        company_terms = set().union(*(set(tokenize(d.text)) for d in documents
                                      if d.kind is DocumentKind.COMPANY))
        self._law_topics = set().union(*(set(tokenize(d.title)) for d in laws)) - company_terms
        self._law_topics.difference_update(tokenize('Источник изменения дополнения редакция'))
        self._relations = build_timeline(tuple(documents)).relations
        self._entities = DocumentIdentityIndex(documents)
        self._documents = {d.document_id: d for d in documents}
        self._client = client
        self._context_cache = cache if cache is not None else EvidenceCache()
        self._top_k = top_k
        self._passage_count = max(1, len(passages))
        self._passages = tuple(passages)
        short = [Passage('discovery-' + d.document_id, d.document_id, d.text, 0, len(d.text))
                 for d in documents if len(d.text) <= 12_000]
        self._discovery = SearchIndex(documents, short)

    def answer(self, query: Query, *, deadline: float | None = None) -> Answer:
        context = self.retrieve(query, deadline=deadline)
        if context.early_answer is not None:
            return context.early_answer
        return answer(query, client=self._client, documents=self._documents, passages=context.passages,
                      deadline=deadline, context_notes=context.context_notes)

    def retrieve(self, query: Query, *, deadline: float | None = None) -> RetrievalContext:
        """Memoize only deterministic BM25 context, never a model result/fallback."""
        from legal_cache import model_scope, request_key

        if self._embedding_search or self._reranked:
            return self._retrieve(query, deadline=deadline)
        key = request_key(self._index.cache_namespace, query, models=model_scope(self._client),
                          options={'top_k': self._top_k, 'retrieval': 'related-structural-v1'})
        return self._context_cache.get_or_build(key, lambda: self._retrieve(query, deadline=deadline),
                                               admit=lambda result: result.early_answer is None)

    def clear_cache(self):
        """Discard query memos; the immutable index remains usable without them."""
        self._context_cache.clear()

    def cache_info(self) -> dict:
        return self._context_cache.info()

    def _retrieve(self, query: Query, *, deadline: float | None = None) -> RetrievalContext:
        """The production retrieval path, without answer generation or evaluation labels."""
        if any(did not in self._documents for did in query.document_ids):
            raise ValueError('Неизвестный document_id')
        identity = self._entities.resolve_query(query)
        if identity.status in {'ambiguous', 'conflict', 'unknown_number'}:
            options = '; '.join(i.title + (': ' + ', '.join(i.party_names) if i.party_names else '')
                                for i in identity.candidates)
            question = 'Уточните номер договора или полное название контрагента.'
            if options:
                question += ' Возможные документы: ' + options
            result = Answer(query.request_id, AnswerStatus.CLARIFICATION, question,
                            missing_information=('Однозначный номер договора и контрагент.',),
                            clarification_question=question)
            return RetrievalContext((), {}, replace(result, answer_text=render_answer(result, {}, {})))
        from legal_search import tokenize

        needs_law = bool(set(tokenize(query.question)) & self._law_topics) or bool(re.search(
            r'\b(?:закон\w*|кодекс\w*|тк|нк|гк|коап|фз)\b', query.question, re.I))
        scoped_ids = identity.document_ids
        if identity.status == 'exact' and needs_law and not query.document_ids:
            scoped_ids = tuple(sorted(set(scoped_ids) | {
                d.document_id for d in self._documents.values() if d.kind is DocumentKind.LAW}))
        effective = replace(query, document_ids=scoped_ids) if identity.status == 'exact' else query
        search_text = retrieval_text(query)
        limit = self._passage_count if effective.document_ids else self._top_k
        hits = (self._index.search(search_text, top_k=limit, deadline=deadline)
                if self._embedding_search or self._reranked
                else self._index.search(search_text, top_k=limit))
        if effective.document_ids:
            hits = tuple(hit for hit in hits if hit.document_id in effective.document_ids)[:self._top_k]
        from legal_search import document_numbers

        selected = [self._index.passage(h.passage_id) for h in hits]
        if needs_law:
            law_hits = self._law_index.search(query.question, top_k=self._top_k)
            selected_ids = {p.passage_id for p in selected}
            selected.extend(self._index.passage(h.passage_id) for h in law_hits
                            if h.passage_id not in selected_ids
                            and (not query.document_ids or h.document_id in query.document_ids))
        chosen = {p.document_id for p in selected}
        if identity.status == 'exact':
            chosen.update(identity.document_ids)
        # Document-level scoring prevents repeated contract headers from hiding
        # a short normative document whose decisive clause has different inflection.
        discovery_text = search_text if identity.status == 'exact' else re.sub(r'\b[12]\d{3}\b', ' ', search_text)
        chosen.update(hit.document_id for hit in self._discovery.search(discovery_text, top_k=3)
                      if not effective.document_ids or hit.document_id in effective.document_ids)
        numbers = set().union(*(document_numbers(self._documents[did].source_name) for did in chosen))
        families = {re.split(r'\bред(?:акция)?\b', self._documents[did].source_name.casefold())[0]
                    for did in chosen if re.search(r'\bред(?:акция)?\b', self._documents[did].source_name.casefold())}
        for document in self._documents.values():
            family = re.split(r'\bред(?:акция)?\b', document.source_name.casefold())[0]
            if numbers & document_numbers(document.source_name) or family in families:
                chosen.add(document.document_id)
        from legal_retrieval import related_documents

        chosen = related_documents(chosen, self._relations, effective.document_ids)
        # Short documents retain all exceptions, dates and amendment scope. Long
        # laws stay passage-based; no source is clipped or relabelled as current.
        used = {p.passage_id for p in selected}
        size = sum(len(p.text) for p in selected)
        for passage in self._passages:
            document = self._documents[passage.document_id]
            if (passage.document_id in chosen and len(document.text) <= 12_000
                    and passage.passage_id not in used
                    and (not effective.document_ids or passage.document_id in effective.document_ids)
                    and size + len(passage.text) <= 32_000):
                selected.append(passage)
                used.add(passage.passage_id)
                size += len(passage.text)
        selected, notes = self._long_articles.expand(tuple(selected), query.question)
        return RetrievalContext(tuple(selected), notes)
