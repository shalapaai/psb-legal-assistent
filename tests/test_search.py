from dataclasses import replace
import math
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
import unittest
from unittest.mock import patch

from legal_chunks import chunk_documents
from legal_contracts import Document, DocumentKind, Passage
from legal_loader import load_corpus
from legal_search import SearchIndex, document_numbers, tokenize

ROOT = Path(__file__).resolve().parents[1]


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.index = SearchIndex(cls.corpus.documents, cls.passages)

    def test_exact_number_prioritizes_correct_contract(self):
        for number, name in [('П-17/2024', 'Альфа-Трейд.txt'), ('ПТ-05/2023', 'Альфа-Трейдинг.txt'),
                             ('А–08–2024', 'Северный Склад.txt')]:
            with self.subTest(number=number):
                hits = self.index.search(number)
                self.assertTrue(hits)
                self.assertTrue(all(h.exact_document_number for h in hits))
                self.assertTrue(all(self.index.document(h.document_id).source_name.endswith(name)
                                    for h in hits))

    def test_middle_clause_and_original_source(self):
        hit = self.index.search('беспрепятственный доступ транспорта', top_k=1)[0]
        passage = self.index.passage(hit.passage_id)
        self.assertIn('4.3.', passage.text)
        passage.validate_in(self.index.document(hit.document_id))
        self.assertGreater(passage.start, 500)

    def test_empty_unknown_and_punctuation(self):
        for query in ('', ' \n', '?!', 'неизвестноесловоксф'):
            self.assertEqual(self.index.search(query), ())
        self.assertEqual(SearchIndex([], []).search('аренда'), ())

    def test_normalization_and_number_boundaries(self):
        self.assertEqual(tokenize('ПРИЁМКА 3.1'), tokenize('приемка 3.1'))
        self.assertEqual(document_numbers('№ П–17/2024'), frozenset({'п-17/2024'}))
        self.assertFalse(document_numbers('П-17/20245'))
        self.assertNotEqual(document_numbers('ПТ-05/2023'), document_numbers('П-05/2023'))

    def test_limits_and_invalid_arguments(self):
        self.assertEqual(len(self.index.search('договор', top_k=1)), 1)
        for limit in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                self.index.search('договор', top_k=limit)
        with self.assertRaises(TypeError):
            self.index.search(None)

    def test_repeated_queries_do_not_rebuild_or_leak_state(self):
        expected = self.index.search('П-17/2024 оплата')
        with patch('legal_search.tokenize', wraps=tokenize) as tokenize_mock:
            self.index.search('аренда')
            self.assertEqual(self.index.search('П-17/2024 оплата'), expected)
            self.assertEqual(tokenize_mock.call_count, 2)
        self.assertEqual(expected, self.index.search('П-17/2024 оплата оплата'))

    def test_order_independent_ties_and_finite_scores(self):
        other = SearchIndex(reversed(self.corpus.documents), reversed(self.passages))
        for query in ('П-17/2024', 'договор', '3.1. плата'):
            hits = self.index.search(query, top_k=30)
            self.assertEqual(hits, other.search(query, top_k=30))
            self.assertTrue(all(math.isfinite(h.score) and h.score >= 0 for h in hits))

    def test_bad_passages_and_duplicate_ids_are_rejected(self):
        d = self.corpus.documents[0]
        p = next(p for p in self.passages if p.document_id == d.document_id)
        for documents, passages in (([d, d], [p]), ([d], [p, p]),
                                    ([], [p]), ([d], [replace(p, text='я' * len(p.text))])):
            with self.assertRaises(ValueError):
                SearchIndex(documents, passages)

    def test_bm25_numeric_formula(self):
        d = Document('d', 't', 's', 'alpha alpha\nbeta', DocumentKind.COMPANY)
        passages = (Passage('a', 'd', 'alpha alpha', 0, 11), Passage('b', 'd', 'beta', 12, 16))
        index = SearchIndex([d], passages)
        hit = index.search('alpha')[0]
        # Tokens: title + filename + body => lengths 4, 3; df(alpha)=1, N=2.
        expected = math.log(2) * 2 * 2.5 / (2 + 1.5 * (0.25 + 0.75 * 4 / 3.5))
        self.assertAlmostEqual(hit.score, expected)
        self.assertEqual(hit.passage_id, 'a')

    def test_built_zip_runs_queries_without_checkout_network_or_site_packages(self):
        from scripts.build_submission import build_submission

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = build_submission(ROOT, root / 'submission.zip')
            isolated = root / 'isolated'
            isolated.mkdir()
            with zipfile.ZipFile(archive) as package:
                package.extractall(isolated)
            data = root / 'data'
            data.mkdir()
            shutil.copyfile(ROOT / 'docs/materials/knowledge-base.zip', data / 'knowledge-base.zip')
            code = (
                "import sys,socket; sys.path.insert(0,sys.argv[1]); "
                "socket.socket.connect=lambda *a: (_ for _ in ()).throw(AssertionError('network')); "
                "from legal_search import main; "
                "main(['--data-dir',sys.argv[2],'--query','ПТ-05/2023','--query','', '--top-k','1'])"
            )
            result = subprocess.run(
                [sys.executable, '-I', '-S', '-B', '-c', code, str(isolated), str(data)],
                cwd=isolated, env={}, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)
            self.assertTrue(output[0]['hits'][0]['exact_document_number'])
            self.assertEqual(output[1]['hits'], [])
