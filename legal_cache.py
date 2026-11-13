"""Bounded process-local evidence memoization; no files, answers or credentials.

Alpha's cache/store.py and agent/insight_cache.py version+input-hash pattern is
adapted here to immutable corpus snapshots and explicit dialogue context.
"""

from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
from threading import Lock

from legal_contracts import Query

CACHE_VERSION = 'evidence-cache-v1'


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def snapshot_key(documents, passages, *, chunking, models=None) -> str:
    """Hash text, metadata, boundaries and selection order, not IDs alone."""
    corpus = digest([d.to_dict() for d in documents])
    chunks = digest([p.to_dict() for p in passages])
    return digest({'version': CACHE_VERSION, 'corpus': corpus, 'chunking': chunking,
                   'passages': chunks, 'models': models})


def request_key(snapshot: str, query: Query, *, models=None, options=None) -> str:
    """Request IDs own answers, but do not change a pure retrieval computation."""
    if not isinstance(query, Query):
        raise TypeError('Ожидается Query')
    data = query.to_dict()
    del data['request_id']
    return digest({'version': CACHE_VERSION, 'snapshot': snapshot, 'query': data,
                   'models': models, 'options': options})


def model_scope(client) -> dict:
    """Read only public model/retrieval settings, also through ObservedClient.

    Deliberately exclude credentials, even their hashes, and network locations.
    This scope is used only for local deterministic retrieval, never vectors or
    generated answers whose reuse could depend on a provider's live state.
    """
    settings = getattr(client, 'settings', None)
    if settings is None:
        settings = getattr(getattr(client, 'client', None), 'settings', None)
    return {name: getattr(settings, name, None) for name in
            ('model', 'embedding_model', 'reranker_model', 'chunker', 'reranker_top_n')}


class EvidenceCache:
    """Thread-safe LRU with defensive copies and a clear-generation boundary.

    A failed build is never stored. Work finishing after clear() may return to
    its original caller, but cannot repopulate the cleared cache.
    """

    def __init__(self, max_entries: int = 64):
        if type(max_entries) is not int or max_entries < 0:
            raise ValueError('Размер кеша должен быть неотрицательным целым')
        self._capacity = max_entries
        self._items = OrderedDict()
        self._lock = Lock()
        self._generation = 0
        self._hits = self._misses = self._evictions = 0

    def get_or_build(self, key: str, build, *, admit=None):
        with self._lock:
            generation = self._generation
            if key in self._items:
                value = self._items[key]
                self._items.move_to_end(key)
                self._hits += 1
                hit = True
            else:
                self._misses += 1
                hit = False
        if hit:
            return deepcopy(value)
        value = build()
        if self._capacity and (admit is None or admit(value)):
            saved = deepcopy(value)
            with self._lock:
                if generation == self._generation:
                    self._items[key] = saved
                    self._items.move_to_end(key)
                    while len(self._items) > self._capacity:
                        self._items.popitem(last=False)
                        self._evictions += 1
        return value

    def clear(self):
        with self._lock:
            self._items.clear()
            self._generation += 1
            self._hits = self._misses = self._evictions = 0

    def info(self) -> dict:
        with self._lock:
            return {'entries': len(self._items), 'max_entries': self._capacity,
                    'hits': self._hits, 'misses': self._misses, 'evictions': self._evictions,
                    'generation': self._generation}
