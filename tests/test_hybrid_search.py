"""Rank fusion and independent source-oracle checks; no real model quality claims."""

import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from legal_batch import process_queries
from legal_chunks import chunk_documents
from legal_contracts import Document, DocumentKind, Query
from legal_engine import RetrievalEngine
from legal_search import HybridSearchIndex, SearchHit
from scripts.ablate_search import compare, comparison, evaluate_mode


class HybridSearchTests(unittest.TestCase):
    def setUp(self):
        self.documents = tuple(Document(f'd{i}', f'Договор С-0{i}/2024', f'Договор С-0{i}-2024.txt',
            f'1. Оплата по документу {i} производится в течение 5 дней.', DocumentKind.COMPANY)
            for i in range(1, 4))
        self.passages = chunk_documents(self.documents)
        self.index = HybridSearchIndex(self.documents, self.passages, None)

    def controlled_ranks(self):
        p1, p2, p3 = self.passages
        self.index.baseline.search = lambda query, top_k=4: (
            SearchHit(p1.passage_id, p1.document_id, 1e12, False),
            SearchHit(p2.passage_id, p2.document_id, .01, False),
            SearchHit(p3.passage_id, p3.document_id, .001, False))
        self.index.embeddings.search = lambda query, **kwargs: (
            (p2.passage_id, -1.0), (p3.passage_id, .01), (p1.passage_id, 1.0))

    def test_fusion_uses_ranks_not_incomparable_bm25_and_cosine_scales(self):
        self.controlled_ranks()
        result = self.index.search('оплата', top_k=3)
        self.assertEqual(result[0].passage_id, self.passages[1].passage_id)
        self.assertAlmostEqual(result[0].score, 1 / 62 + 1 / 61)
        self.assertEqual(len({r.passage_id for r in result}), 3)
        self.assertTrue(all(self.index.passage(r.passage_id) in self.passages for r in result))

    def test_exact_document_number_is_prioritized_independently_of_fusion_score(self):
        self.controlled_ranks()
        result = self.index.search('С-01/2024', top_k=3)
        self.assertEqual(result[0].document_id, 'd1')
        self.assertTrue(result[0].exact_document_number)
        self.assertFalse(any(r.exact_document_number for r in result[1:]))

    def test_missing_or_failed_vectors_return_original_bm25_hits_and_scores(self):
        for query in ('оплата', 'С-01/2024', 'несуществующийтермин', ''):
            self.assertEqual(self.index.search(query), self.index.baseline.search(query))

    def test_query_api_failure_keeps_original_bm25_without_rebuilding_corpus(self):
        class Client:
            settings = SimpleNamespace(embedding_model='synthetic')
            failed = False
            calls = []

            def embeddings(self, texts, **kwargs):
                self.calls.append(len(texts))
                if self.failed:
                    raise RuntimeError('synthetic-private-error')
                return [[1, 0] for text in texts]
        client = Client()
        index = HybridSearchIndex(self.documents, self.passages, client)
        self.assertEqual(client.calls, [3])
        client.failed = True
        for query in ('оплата', 'С-01/2024'):
            self.assertEqual(index.search(query), index.baseline.search(query))
        self.assertEqual(client.calls, [3, 1, 1])
        self.assertEqual(index.embeddings.build_requests, 1)

    def test_ties_are_stable_and_deadline_is_forwarded(self):
        p1, p2 = self.passages[:2]
        self.index.baseline.search = lambda query, top_k=4: (
            SearchHit(p1.passage_id, p1.document_id, 2, False),
            SearchHit(p2.passage_id, p2.document_id, 1, False))
        received = []
        def vectors(query, *, top_k, deadline):
            received.append((top_k, deadline))
            return ((p2.passage_id, 1), (p1.passage_id, 0))
        self.index.embeddings.search = vectors
        result = self.index.search('оплата', top_k=2, deadline=12345)
        self.assertEqual([r.passage_id for r in result], sorted([p1.passage_id, p2.passage_id]))
        self.assertEqual(received, [(20, 12345)])

    def test_fallback_engine_preserves_full_successful_csv_and_default_stays_offline(self):
        class Completer:
            def complete(self, messages, **kwargs):
                payload = json.loads(messages[1]['content'])
                if 'claims' in payload:
                    draft = {'supported': [True] * len(payload['claims'])}
                else:
                    p = payload['context'][0]
                    draft = {'status': 'answered', 'claims': [{'text': p['text'], 'passage_ids': [p['passage_id']]}],
                             'missing_information': [], 'clarification_question': None, 'reason': None}
                return SimpleNamespace(text=json.dumps(draft))
        baseline = RetrievalEngine(self.documents, self.passages, Completer())
        unavailable = SimpleNamespace(settings=SimpleNamespace(embedding_model=None))
        hybrid = RetrievalEngine(self.documents, self.passages, Completer(),
                                 embedding_client=unavailable, embedding_mode='hybrid')
        queries = (Query('1', 'Срок оплаты по С-01/2024?'), Query('2', 'Срок оплаты по С-02/2024?'))
        rows = process_queries(queries, baseline)
        self.assertEqual(rows, process_queries(queries, hybrid))
        self.assertTrue(all('техническ' not in row['answer'] for row in rows))

    def test_source_oracle_detects_missing_condition_and_forbidden_document(self):
        p1, p2 = self.passages[:2]
        case = {'case_id': 'independent-negative', 'forbidden_document_ids': ['d1']}
        evidence = [{'document_id': 'd2', 'start_char': p2.start, 'end_char': p2.end, 'quote': p2.text}]
        cases = (('long-context-cases.jsonl', case,
                  Query('audit', 'Условия договора', document_ids=('d1',)), evidence),)
        report = evaluate_mode(self.documents, self.passages, cases)
        self.assertEqual(report['passed'], 0)
        self.assertEqual(report['cases'][0]['evidence_missing'], [0])
        self.assertEqual(report['cases'][0]['forbidden_documents'], ['d1'])

    def test_expired_evaluation_is_incomplete_not_a_success(self):
        case = ('cases.jsonl', {'case_id': 'not-run'}, Query('id', 'оплата'), [])
        report = evaluate_mode(self.documents, self.passages, [case], deadline=time.monotonic() - 1)
        self.assertFalse(report['complete_dataset'])
        self.assertEqual(report['total'], 0)
        self.assertIsNone(report['retrieval_and_message_assembly_ms']['p95'])

    def test_equal_total_passes_do_not_hide_different_regressions(self):
        a = {'cases': [{'group': 'g', 'case_id': '1', 'passed': True},
                       {'group': 'g', 'case_id': '2', 'passed': False}]}
        b = {'cases': [{'group': 'g', 'case_id': '1', 'passed': False},
                       {'group': 'g', 'case_id': '2', 'passed': True}], 'complete_dataset': True}
        result = comparison(a, b)
        self.assertEqual(result['regressed_cases'], ['g/1'])
        self.assertEqual(result['improved_cases'], ['g/2'])

    def test_frozen_comparison_never_promotes_synthetic_or_fallback_to_live(self):
        with patch.dict('os.environ', {}, clear=True):
            report = compare()
        self.assertEqual(report['modes']['bm25']['cases'], report['modes']['hybrid_no_access']['cases'])
        self.assertEqual(report['modes']['bm25']['total'], 75)
        self.assertEqual(report['modes']['bm25']['passed'], 75)
        self.assertEqual(report['decision']['selected_mode'], 'bm25')
        self.assertFalse(report['live']['request_attempted'])
        self.assertFalse(report['legal_quality_evaluated'])
        self.assertFalse(report['modes']['hybrid_synthetic']['semantic_quality_evaluated'])
        self.assertTrue(report['modes']['hybrid_synthetic']['vector_used_queries'] > 0)
        self.assertNotIn('synthetic-ablation-only', json.dumps(report))


if __name__ == '__main__':
    unittest.main()
