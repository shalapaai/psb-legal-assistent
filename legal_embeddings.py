"""Optional in-memory embedding experiment; original evidence is never truncated."""

import hashlib
import json
import math
import time

from legal_contracts import require_unique
from legal_cache import snapshot_key
from legal_chunks import CHUNKING_VERSION


def _unit(vector, dimension=None):
    if (not isinstance(vector, (list, tuple)) or not vector
            or dimension is not None and len(vector) != dimension):
        raise ValueError('Invalid vector dimension')
    values = []
    for value in vector:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError('Invalid vector value')
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('Non-finite vector')
        values.append(number)
    scale = max(abs(v) for v in values)
    if not scale:
        raise ValueError('Zero vector')
    scaled = [v / scale for v in values]
    length = math.sqrt(math.fsum(v * v for v in scaled))
    return tuple(v / length for v in scaled)


class EmbeddingIndex:
    """Build once in bounded batches; publish only a complete immutable snapshot.

    search() returns None on unavailable vectors/query failure: the caller must
    use BM25. No persistent cache, synthetic model ID or automatic model discovery.
    """

    def __init__(self, documents, passages, client, *, batch_size=16,
                 max_batch_characters=16_000, build_timeout_seconds=30, deadline=None):
        documents, passages = tuple(documents), tuple(passages)
        require_unique(tuple(d.document_id for d in documents), 'documents')
        require_unique(tuple(p.passage_id for p in passages), 'passages')
        registry = {d.document_id: d for d in documents}
        for passage in passages:
            if passage.document_id not in registry:
                raise ValueError('Unknown document')
            passage.validate_in(registry[passage.document_id])
        if (type(batch_size) is not int or batch_size <= 0
                or type(max_batch_characters) is not int or max_batch_characters <= 0
                or isinstance(build_timeout_seconds, bool) or not isinstance(build_timeout_seconds, (int, float))
                or not math.isfinite(build_timeout_seconds) or build_timeout_seconds <= 0):
            raise ValueError('Invalid embedding batch limits')
        if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                                     or not math.isfinite(deadline)):
            raise ValueError('Invalid deadline')
        texts = tuple('\n'.join((registry[p.document_id].title, p.locator or '', p.text)) for p in passages)
        self._ids = tuple(p.passage_id for p in passages)
        self.manifest_sha256 = hashlib.sha256(json.dumps([
            (p.passage_id, p.document_id, p.start, p.end, hashlib.sha256(t.encode()).hexdigest())
            for p, t in zip(passages, texts)], ensure_ascii=False).encode()).hexdigest()
        self._client = client
        self._max_input_characters = max_batch_characters
        self._base_url = getattr(getattr(client, 'settings', None), 'base_url', None)
        self._vectors = ()
        self.dimension = None
        self.build_requests = 0
        self.status = 'not_configured'
        model = getattr(getattr(client, 'settings', None), 'embedding_model', None)
        self._model = model
        self.cache_namespace = None
        self.model_sha256 = None
        if not isinstance(model, str) or not model.strip() or model == 'EMB_MODEL':
            return
        self.cache_namespace = snapshot_key(documents, passages, chunking=CHUNKING_VERSION,
                                            models={'embedding': model, 'endpoint': self._base_url
                                                    if isinstance(self._base_url, str) else None})
        self.model_sha256 = hashlib.sha256(model.encode()).hexdigest()
        if not passages:
            self.status = 'empty_corpus'
            return
        if any(len(t) > max_batch_characters for t in texts):
            self.status = 'input_too_large'
            return
        stop = min(time.monotonic() + build_timeout_seconds, deadline) if deadline is not None else time.monotonic() + build_timeout_seconds
        staged = []
        try:
            start = 0
            while start < len(texts):
                end, characters = start, 0
                while end < len(texts) and end - start < batch_size and characters + len(texts[end]) <= max_batch_characters:
                    characters += len(texts[end])
                    end += 1
                if time.monotonic() >= stop:
                    raise TimeoutError()
                self.build_requests += 1
                raw = client.embeddings(list(texts[start:end]), deadline=stop)
                if not isinstance(raw, list) or len(raw) != end - start:
                    raise ValueError('Missing vectors')
                for vector in raw:
                    normalized = _unit(vector, len(staged[0]) if staged else None)
                    staged.append(normalized)
                start = end
            if time.monotonic() >= stop:
                raise TimeoutError()
        except Exception:
            self.status = 'deadline_exceeded' if time.monotonic() >= stop else 'build_failed'
            return
        self._vectors = tuple(staged)
        self.dimension = len(staged[0])
        self.status = 'ready'

    @property
    def passage_ids(self):
        return self._ids

    def search(self, query, *, top_k=4, deadline=None):
        if not isinstance(query, str) or type(top_k) is not int or top_k <= 0:
            raise ValueError('Invalid embedding query')
        if self.status != 'ready':
            return None
        if getattr(getattr(self._client, 'settings', None), 'embedding_model', None) != self._model:
            return None
        if getattr(getattr(self._client, 'settings', None), 'base_url', None) != self._base_url:
            return None
        if len(query) > self._max_input_characters:
            return None
        if not query.strip():
            return ()
        stop = time.monotonic() + 30
        if deadline is not None:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
                raise ValueError('Invalid deadline')
            stop = min(stop, deadline)
        if time.monotonic() >= stop:
            return None
        try:
            raw = self._client.embeddings([query], deadline=stop)
            if not isinstance(raw, list) or len(raw) != 1:
                raise ValueError('Missing query vector')
            vector = _unit(raw[0], self.dimension)
            if time.monotonic() >= stop:
                return None
        except Exception:
            return None
        scored = [(pid, max(-1.0, min(1.0, math.fsum(a * b for a, b in zip(v, vector)))))
                  for pid, v in zip(self._ids, self._vectors)]
        return tuple(sorted(scored, key=lambda item: (-item[1], item[0]))[:top_k])
