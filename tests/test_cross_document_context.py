"""Cross-document context acceptance against actual organizer sources."""

import json
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_contracts import Query
from legal_engine import RetrievalEngine
from legal_loader import load_corpus
from legal_retrieval import related_documents


class Capture:
    def complete(self, messages, **kwargs):
        self.context = json.loads(messages[1]['content'])['context']
        raise RuntimeError('Capture only; no model')


class CrossDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(Path(__file__).resolve().parents[1] / 'docs/materials')

    def doc(self, name):
        return next(d for d in self.corpus.documents if name in d.source_name)

    def test_letter_and_both_editions_form_connected_context(self):
        ids = {self.doc(name).document_id for name in ('Письмо', 'ред 2023', 'ред 2025')}
        for source in ids:
            self.assertEqual(related_documents({source}, self.corpus.relations), ids)

    def test_addendum_expands_to_original_but_not_other_contract(self):
        ids = {self.doc(name).document_id for name in ('Доп соглашение', 'Договор поставки П-17')}
        for source in ids:
            self.assertEqual(related_documents({source}, self.corpus.relations), ids)

    def test_explicit_scope_and_empty_context_are_preserved(self):
        letter = self.doc('Письмо').document_id
        self.assertEqual(related_documents({letter}, self.corpus.relations, (letter,)), {letter})
        self.assertEqual(related_documents(set(), self.corpus.relations), set())

    def test_engine_delivers_letter_conditions_with_regulation(self):
        capture = Capture()
        engine = RetrievalEngine(self.corpus.documents, chunk_documents(self.corpus.documents), capture)
        engine.answer(Query('context', 'Для иностранного договора после 21.04.2025 гарантирован ли общий срок согласования ровно восемь рабочих дней: 3+2+3?'))
        text = '\n'.join(p['text'] for p in capture.context)
        self.assertIn('Санкционную проверку проводит служба комплаенс', text)
        self.assertIn('5.4.', text)

    def test_engine_addendum_keeps_original_clause_and_condition(self):
        capture = Capture()
        engine = RetrievalEngine(self.corpus.documents, chunk_documents(self.corpus.documents), capture)
        engine.answer(Query('address', 'Какой адрес доставки по П-17/2024?'))
        ids = {p['document_id'] for p in capture.context}
        self.assertIn(self.doc('Доп соглашение').document_id, ids)
        self.assertNotIn(self.doc('Договор поставки ПТ-05').document_id, ids)
        text = '\n'.join(p['text'] for p in capture.context)
        self.assertIn('после 1 октября 2024', text)
        self.assertIn('ул. Складская', text)
