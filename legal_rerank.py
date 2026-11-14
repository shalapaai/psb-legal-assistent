from dataclasses import dataclass
import time

from legal_search import SearchHit

STARTER_DEFAULT_MODEL = 'cohere/rerank-5-fast'
CANDIDATE_POOL = 20


@dataclass(frozen=True, slots=True)
class RerankOutcome:
    status: str
    candidates: int
    seconds: float


def reranker_model(client) -> str | None:
    settings = getattr(client, 'settings', None)
    model = getattr(settings, 'reranker_model', None)
    if not isinstance(model, str) or not model.strip():
        return None
    if model.strip().casefold() == STARTER_DEFAULT_MODEL:
        return None
    return model.strip()


def reorder(hits: tuple[SearchHit, ...], ranked) -> tuple[SearchHit, ...]:
    order, seen = [], set()
    for item in ranked:
        index = getattr(item, 'index', None)
        if type(index) is not int or not 0 <= index < len(hits) or index in seen:
            raise ValueError('Реранкер вернул неверный индекс')
        seen.add(index)
        order.append(index)
    order += [i for i in range(len(hits)) if i not in seen]
    exact = [i for i in order if hits[i].exact_document_number]
    rest = [i for i in order if not hits[i].exact_document_number]
    return tuple(hits[i] for i in exact + rest)


class RerankedSearch:
    def __init__(self, index, client, *, pool: int = CANDIDATE_POOL, clock=time.monotonic):
        self._index = index
        self._client = client
        self._model = reranker_model(client)
        self._pool = pool
        self._clock = clock
        self.outcomes: list[RerankOutcome] = []
        base = getattr(index, 'cache_namespace', 'search')
        self.cache_namespace = f'{base}:rerank:{self._model}' if self._model else base

    @property
    def enabled(self) -> bool:
        return self._model is not None

    def passage(self, passage_id):
        return self._index.passage(passage_id)

    def document(self, document_id):
        return self._index.document(document_id)

    def search(self, query: str, *, top_k: int = 4, deadline: float | None = None):
        if not self.enabled or top_k >= self._pool:
            return self._index.search(query, top_k=top_k)
        pool = self._index.search(query, top_k=max(top_k, self._pool))
        if len(pool) < 2:
            return pool[:top_k]
        started = self._clock()
        try:
            ranked = self._client.rerank(query, [self._index.passage(h.passage_id).text for h in pool],
                                         top_n=len(pool), deadline=deadline)
            result = reorder(pool, ranked)
            status = 'reranked'
        except Exception:
            result, status = pool, 'fallback_bm25'
        self.outcomes.append(RerankOutcome(status, len(pool), self._clock() - started))
        return result[:top_k]
