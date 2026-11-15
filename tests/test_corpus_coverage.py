"""The source audit must detect lost text and invalid references, without an LLM."""

from dataclasses import replace
import json
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_loader import load_corpus
from scripts.check_corpus_coverage import audit, check_documents, covers

ROOT = Path(__file__).resolve().parents[1]


class CorpusCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.inventory = json.loads((ROOT / 'docs/materials/corpus-inventory.json').read_text())

    def test_current_corpus_and_both_development_contexts(self):
        report = audit(ROOT / 'docs/materials', ROOT / 'docs/materials/corpus-inventory.json',
                       ROOT / 'eval/cases.jsonl')
        self.assertTrue(report['passed'], report['errors'])
        self.assertTrue(report['stable_passage_ids'])
        self.assertEqual(report['documents'], len(self.inventory))
        self.assertTrue(all(all(r['source_probes'].values()) for r in report['document_checks']))
        self.assertTrue(report['development']['instruction_documents'])
        self.assertTrue(all(r['useful_fact_spans_checked'] > 0
                            for r in report['development']['instruction_documents']))
        self.assertFalse(report['model_called'])

    def test_changed_inventory_is_not_silently_accepted(self):
        inventory = [dict(row) for row in self.inventory]
        inventory[0]['sha256'] = '0' * 64
        _, errors = check_documents(self.corpus, self.passages, inventory)
        self.assertIn('inventory_mismatch', errors)

    def test_missing_middle_and_end_are_detected(self):
        doc = max(self.corpus.documents, key=lambda d: len(d.text))
        chunks = [p for p in self.passages if p.document_id == doc.document_id]
        for removed in (chunks[len(chunks) // 2], chunks[-1]):
            with self.subTest(removed=removed.passage_id):
                rows, errors = check_documents(self.corpus,
                                                tuple(p for p in self.passages if p is not removed),
                                                self.inventory)
                self.assertTrue(errors)
                self.assertFalse(next(r for r in rows if r['document_id'] == doc.document_id)['passed'])

    def test_wrong_text_id_and_locator_are_detected(self):
        first = self.passages[0]
        changes = (replace(first, document_id='missing-document'),
                   replace(first, text='X' + first.text[1:]),
                   replace(first, locator='п. 999999'))
        for corrupted in changes:
            with self.subTest(change=corrupted):
                _, errors = check_documents(self.corpus, (corrupted,) + self.passages[1:], self.inventory)
                self.assertTrue(errors)
        _, errors = check_documents(self.corpus, self.passages + (first,), self.inventory)
        self.assertIn('duplicate_passage_id', errors)

    def test_union_coverage_cannot_jump_over_a_gap(self):
        self.assertTrue(covers(5, 20, [(0, 10), (10, 25)]))
        self.assertTrue(covers(5, 20, [(0, 15), (10, 25)]))
        self.assertFalse(covers(5, 20, [(0, 10), (11, 25)]))
        self.assertFalse(covers(5, 20, []))


if __name__ == '__main__':
    unittest.main()
