"""Synthetic vector tests prove transport/mapping/reuse, never semantic quality."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from types import SimpleNamespace
import time
import unittest

import httpx

from legal_batch import process_queries
from legal_chunks import chunk_documents
from legal_client import ProxyClient
from legal_config import Settings
from legal_contracts import Document, DocumentKind, Query
from legal_embeddings import EmbeddingIndex
from legal_engine import RetrievalEngine
from legal_search import EmbeddingSearchIndex, SearchIndex


class FakeEmbeddings:
    def __init__(self, model='fixture'):
        self.settings = SimpleNamespace(embedding_model=model)
        self.calls = []
        self.failure = False

    def embeddings(self, texts, *, deadline=None):
        self.calls.append((tuple(texts), deadline))
        if self.failure:
            raise RuntimeError('synthetic-private-provider-error')
        return [[1.0, 0.0] if 'оплат' in text.casefold() else [0.0, 1.0] for text in texts]


class EmbeddingTests(unittest.TestCase):
    def setUp(self):
        self.documents = (
            Document('payment', 'Договор С-01', 'Договор С-01.txt',
                     '1. Оплата производится в течение 5 дней.', DocumentKind.COMPANY),
            Document('warehouse', 'Договор С-02', 'Договор С-02.txt',
                     '1. Склад расположен по адресу, указанному в договоре.', DocumentKind.COMPANY),
        )
        self.passages = chunk_documents(self.documents)

    def test_corpus_is_embedded_once_and_queries_only_encode_one_text(self):
        client = FakeEmbeddings()
        index = EmbeddingIndex(self.documents, self.passages, client, batch_size=1)
        self.assertEqual(index.status, 'ready')
        self.assertEqual(index.passage_ids, tuple(p.passage_id for p in self.passages))
        self.assertEqual(len(client.calls), 2)
        snapshot = index._vectors
        self.assertEqual(index.search('оплата')[0][0], self.passages[0].passage_id)
        self.assertEqual(index.search('склад')[0][0], self.passages[1].passage_id)
        self.assertEqual(len(client.calls), 4)
        self.assertTrue(all(len(texts) == 1 for texts, _ in client.calls))
        self.assertIs(index._vectors, snapshot)
        self.assertEqual(client.calls[0][1], client.calls[1][1])

    def test_limits_preserve_all_original_text_and_never_truncate_long_fragments(self):
        client = FakeEmbeddings()
        index = EmbeddingIndex(self.documents, self.passages, client, max_batch_characters=160)
        self.assertEqual(index.status, 'ready')
        self.assertTrue(all(sum(map(len, texts)) <= 160 for texts, _ in client.calls))
        for passage in self.passages:
            self.assertTrue(any(passage.text in text for texts, _ in client.calls for text in texts))
        blocked = FakeEmbeddings()
        index = EmbeddingIndex(self.documents, self.passages, blocked, max_batch_characters=10)
        self.assertEqual(index.status, 'input_too_large')
        self.assertEqual(blocked.calls, [])

    def test_no_model_or_expired_budget_makes_no_call_and_returns_exact_bm25(self):
        baseline = SearchIndex(self.documents, self.passages)
        for client, limits in [(FakeEmbeddings(None), {}), (FakeEmbeddings(), {'deadline': time.monotonic() - 1})]:
            with self.subTest(limits=limits):
                index = EmbeddingSearchIndex(self.documents, self.passages, client, **limits)
                self.assertEqual(index.search('оплата'), baseline.search('оплата'))
                self.assertEqual(client.calls, [])

    def test_partial_build_is_not_published_and_is_never_rebuilt_per_question(self):
        client = FakeEmbeddings()
        original = client.embeddings
        def broken(texts, *, deadline=None):
            return original(texts, deadline=deadline) if not client.calls else []
        client.embeddings = broken
        index = EmbeddingSearchIndex(self.documents, self.passages, client, batch_size=1)
        self.assertEqual(index.embeddings.status, 'build_failed')
        self.assertEqual(index.embeddings._vectors, ())
        self.assertEqual(index.search('оплата'), index.baseline.search('оплата'))
        self.assertEqual(index.search('склад'), index.baseline.search('склад'))
        self.assertEqual(index.embeddings.build_requests, 2)

    def test_bad_and_zero_vectors_are_rejected(self):
        for bad in ([0, 0], [float('nan'), 1], [True, 1], [1, float('inf')], [1]):
            with self.subTest(bad=bad):
                client = FakeEmbeddings()
                client.embeddings = lambda texts, deadline=None: [[1, 0], bad]
                index = EmbeddingIndex(self.documents, self.passages, client)
                self.assertEqual(index.status, 'build_failed')
                self.assertIsNone(index.search('оплата'))

    def test_query_failure_and_changed_model_do_not_reindex_or_mix_spaces(self):
        client = FakeEmbeddings()
        index = EmbeddingSearchIndex(self.documents, self.passages, client)
        client.failure = True
        self.assertEqual(index.search('оплата'), index.baseline.search('оплата'))
        client.failure = False
        self.assertEqual(index.search('склад')[0].document_id, 'warehouse')
        before = len(client.calls)
        client.settings.embedding_model = 'changed-model'
        self.assertEqual(index.search('оплата'), index.baseline.search('оплата'))
        self.assertEqual(len(client.calls), before)
        self.assertEqual(index.embeddings.build_requests, 1)

    def test_registry_and_manifest_bind_original_passages(self):
        client = FakeEmbeddings()
        index = EmbeddingIndex(self.documents, self.passages, client)
        changed_documents = (replace(self.documents[0], title='Другое название'), self.documents[1])
        changed = EmbeddingIndex(changed_documents, self.passages, client)
        self.assertNotEqual(index.manifest_sha256, changed.manifest_sha256)
        bad = (replace(self.passages[0], text='X' * len(self.passages[0].text)), self.passages[1])
        calls = len(client.calls)
        with self.assertRaises(ValueError):
            EmbeddingIndex(self.documents, bad, client)
        self.assertEqual(len(client.calls), calls)

    def test_expired_or_bad_query_vector_falls_back_without_damaging_corpus(self):
        client = FakeEmbeddings()
        index = EmbeddingSearchIndex(self.documents, self.passages, client)
        snapshot = index.embeddings._vectors
        calls = len(client.calls)
        self.assertEqual(index.search('оплата', deadline=time.monotonic() - 1), index.baseline.search('оплата'))
        self.assertEqual(len(client.calls), calls)
        self.assertEqual(index.search('я' * 16_001), index.baseline.search('я' * 16_001))
        self.assertEqual(len(client.calls), calls)
        self.assertEqual(index.search(''), ())
        self.assertEqual(len(client.calls), calls)
        client.embeddings = lambda texts, deadline=None: [[1, 0, 0]]
        self.assertEqual(index.search('оплата'), index.baseline.search('оплата'))
        self.assertIs(index.embeddings._vectors, snapshot)

    def test_changed_proxy_cannot_mix_a_new_embedding_space(self):
        client = FakeEmbeddings()
        index = EmbeddingSearchIndex(self.documents, self.passages, client)
        before = len(client.calls)
        client.settings.base_url = 'http://another-synthetic.invalid/v1'
        self.assertEqual(index.search('оплата'), index.baseline.search('оплата'))
        self.assertEqual(len(client.calls), before)

    def test_proxy_restores_reversed_response_indices_before_mapping_to_passage_ids(self):
        settings = Settings('http://synthetic.invalid/v1', 'synthetic-key', 'fixture', embedding_model='fixture')
        def respond(request):
            texts = json.loads(request.content)['input']
            data = [{'index': i, 'embedding': [1, 0] if 'Оплата' in text or text == 'оплата' else [0, 1]}
                    for i, text in enumerate(texts)]
            return httpx.Response(200, json={'data': data[::-1]})
        with ProxyClient(settings, transport=httpx.MockTransport(respond)) as client:
            index = EmbeddingSearchIndex(self.documents, self.passages, client)
            hit = index.search('оплата')[0]
            self.assertEqual(hit.passage_id, self.passages[0].passage_id)
            self.assertAlmostEqual(hit.score, 1.0)

    def test_default_engine_stays_bm25_and_embedding_failure_does_not_break_csv(self):
        calls = []
        settings = Settings('http://synthetic.invalid/v1', 'synthetic-key', 'fixture',
                            embedding_model='fixture', max_retries=0)
        def respond(request):
            calls.append(request.url.path)
            if request.url.path.endswith('/embeddings'):
                return httpx.Response(503)
            payload = json.loads(json.loads(request.content)['messages'][1]['content'])
            if 'claims' in payload:
                result = {'supported': [True] * len(payload['claims'])}
            else:
                p = payload['context'][0]
                result = {'status': 'answered', 'claims': [{'text': p['text'], 'passage_ids': [p['passage_id']]}],
                          'missing_information': [], 'clarification_question': None, 'reason': None}
            return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(result)}, 'finish_reason': 'stop'}]})
        queries = (Query('1', 'Срок оплаты по договору С-01?'), Query('2', 'Срок оплаты по договору С-01?'))
        with ProxyClient(settings, transport=httpx.MockTransport(respond)) as client:
            baseline = RetrievalEngine(self.documents, self.passages, client)
            expected = process_queries(queries, baseline)
            self.assertNotIn('/v1/embeddings', calls)
            experiment = RetrievalEngine(self.documents, self.passages, client, embedding_client=client)
            self.assertEqual(process_queries(queries, experiment), expected)
            self.assertEqual(calls.count('/v1/embeddings'), 1)
            self.assertTrue(all('техническ' not in row['answer'] for row in expected))

    def test_parallel_queries_reuse_immutable_corpus(self):
        client = FakeEmbeddings()
        index = EmbeddingIndex(self.documents, self.passages, client)
        snapshot = index._vectors
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(index.search, ['оплата', 'склад'] * 4))
        self.assertEqual(len(client.calls), 9)
        self.assertEqual(results[0], results[2])
        self.assertIs(index._vectors, snapshot)


if __name__ == '__main__':
    unittest.main()
