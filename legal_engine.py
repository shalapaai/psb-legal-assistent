"""Shared engine boundary with explicit selected context; retrieval comes later."""

from collections.abc import Mapping, Sequence
from typing import Protocol

from legal_contracts import Answer, Document, Passage, Query
from legal_generation import Completer, generate_answer


class Engine(Protocol):
    def answer(self, query: Query) -> Answer:
        """Answer this request without retaining another request's history."""
        ...


class EngineNotConfigured(RuntimeError):
    """The project skeleton has no connected retrieval/generation pipeline yet."""


def answer(
    query: Query, *, client: Completer | None = None,
    documents: Mapping[str, Document] | None = None,
    passages: Sequence[Passage] | None = None, deadline: float | None = None,
) -> Answer:
    """Single boundary for batch/web, with explicitly selected context and client."""
    if not isinstance(query, Query):
        raise TypeError("Ожидается Query")
    if client is None or documents is None or passages is None:
        raise EngineNotConfigured("Передайте клиент и отобранный контекст; автоматический поиск ещё не подключён")
    return generate_answer(query, documents, passages, client, deadline=deadline)


class RetrievalEngine:
    """One reusable BM25 index and the same selected-context answer boundary."""

    def __init__(self, documents: Sequence[Document], passages: Sequence[Passage],
                 client: Completer, *, top_k: int = 4):
        from legal_search import SearchIndex

        if type(top_k) is not int or top_k <= 0:
            raise ValueError('top_k должен быть положительным целым')
        self._index = SearchIndex(documents, passages)
        self._documents = {d.document_id: d for d in documents}
        self._client = client
        self._top_k = top_k
        self._passage_count = max(1, len(passages))

    def answer(self, query: Query) -> Answer:
        search_text = '\n'.join([m.content for m in query.history] + [query.question])
        if any(did not in self._documents for did in query.document_ids):
            raise ValueError('Неизвестный document_id')
        limit = self._passage_count if query.document_ids else self._top_k
        hits = self._index.search(search_text, top_k=limit)
        if query.document_ids:
            hits = tuple(hit for hit in hits if hit.document_id in query.document_ids)[:self._top_k]
        selected = tuple(self._index.passage(h.passage_id) for h in hits)
        return answer(query, client=self._client, documents=self._documents, passages=selected)
