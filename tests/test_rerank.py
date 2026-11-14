import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import httpx

from legal_chunks import chunk_documents
from legal_client import ProxyClient
from legal_config import Settings
from legal_contracts import Query
from legal_engine import RetrievalEngine
from legal_loader import load_corpus
from legal_rerank import STARTER_DEFAULT_MODEL, RerankedSearch, reorder, reranker_model
from legal_search import SearchHit, SearchIndex

ROOT = Path(__file__).resolve().parents[1]
QUESTION = 'Какая налоговая ставка по НДС при реализации продовольственных товаров?'


def settings(model):
    return Settings('http://proxy.invalid/v1', 'test-key', 'gen-model', reranker_model=model, max_retries=0)


class RerankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.index = SearchIndex(cls.corpus.documents, cls.passages)

    def client(self, handler, model='platform-reranker-id'):
        self.requests = []

        def record(request):
            self.requests.append(json.loads(request.content))
            return handler(request)
        return ProxyClient(settings(model), transport=httpx.MockTransport(record))

    def test_starter_default_and_missing_model_never_call_the_proxy(self):
        for model in (STARTER_DEFAULT_MODEL, STARTER_DEFAULT_MODEL.upper(), None):
            with self.client(lambda r: httpx.Response(200, json={'results': []}), model=model) as client:
                search = RerankedSearch(self.index, client)
                self.assertFalse(search.enabled)
                self.assertEqual(search.search(QUESTION, top_k=4), self.index.search(QUESTION, top_k=4))
            self.assertEqual(self.requests, [])
        self.assertIsNone(reranker_model(SimpleNamespace()))

    def test_model_comes_only_from_settings(self):
        with self.client(lambda r: httpx.Response(200, json={'results': [{'index': 0}]})) as client:
            RerankedSearch(self.index, client).search(QUESTION, top_k=4)
        self.assertEqual(self.requests[0]['model'], 'platform-reranker-id')
        self.assertEqual(len(self.requests[0]['documents']), 20)

    def test_invalid_index_is_rejected_and_bm25_order_returned(self):
        for results in ([{'index': 99}], [{'index': 1}, {'index': 1}], [{'index': -1}], [{'index': '0'}]):
            with self.client(lambda r, data=results: httpx.Response(200, json={'results': data})) as client:
                search = RerankedSearch(self.index, client)
                self.assertEqual(search.search(QUESTION, top_k=4), self.index.search(QUESTION, top_k=4))
                self.assertEqual(search.outcomes[-1].status, 'fallback_bm25')

    def test_duck_typed_reranker_with_bad_index_falls_back(self):
        bad = SimpleNamespace(settings=SimpleNamespace(reranker_model='x'),
                              rerank=lambda *a, **k: (SimpleNamespace(index=500),))
        search = RerankedSearch(self.index, bad)
        self.assertEqual(search.search(QUESTION, top_k=3), self.index.search(QUESTION, top_k=3))

    def test_proxy_failure_returns_the_verified_order(self):
        with self.client(lambda r: httpx.Response(503)) as client:
            search = RerankedSearch(self.index, client)
            self.assertEqual(search.search(QUESTION, top_k=5), self.index.search(QUESTION, top_k=5))
        self.assertEqual(search.outcomes[-1].status, 'fallback_bm25')

    def test_partial_ranking_keeps_unranked_candidates_in_bm25_order(self):
        hits = tuple(SearchHit(f'p{i}', 'd', 1.0, False) for i in range(4))
        self.assertEqual([h.passage_id for h in reorder(hits, [SimpleNamespace(index=2)])],
                         ['p2', 'p0', 'p1', 'p3'])

    def test_exact_document_number_stays_ahead_of_model_order(self):
        hits = (SearchHit('a', 'd', 1.0, True), SearchHit('b', 'd', 1.0, False), SearchHit('c', 'd', 1.0, False))
        ranked = [SimpleNamespace(index=2), SimpleNamespace(index=1), SimpleNamespace(index=0)]
        self.assertEqual([h.passage_id for h in reorder(hits, ranked)], ['a', 'c', 'b'])

    def test_scoped_search_over_whole_corpus_is_not_sent_to_the_proxy(self):
        with self.client(lambda r: httpx.Response(200, json={'results': [{'index': 0}]})) as client:
            RerankedSearch(self.index, client).search(QUESTION, top_k=len(self.passages))
        self.assertEqual(self.requests, [])

    def test_engine_without_reranker_is_unchanged_and_fallback_matches_bm25(self):
        query = Query('1', QUESTION)
        plain = RetrievalEngine(self.corpus.documents, self.passages, None).retrieve(query)
        with self.client(lambda r: httpx.Response(500)) as client:
            failing = RetrievalEngine(self.corpus.documents, self.passages, None, reranker=client)
            self.assertEqual(failing.retrieve(query).passages, plain.passages)

    def test_reranked_context_is_not_memoized(self):
        with self.client(lambda r: httpx.Response(500)) as client:
            engine = RetrievalEngine(self.corpus.documents, self.passages, None, reranker=client)
            engine.retrieve(Query('1', QUESTION))
            engine.retrieve(Query('1', QUESTION))
        self.assertEqual(len(self.requests), 4)


if __name__ == '__main__':
    unittest.main()
