"""Source completeness regressions; scripted responses do not measure judge quality."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_chunks import chunk_document, chunk_documents, is_editorial_text, law_sections
from legal_contracts import Document, DocumentKind, Query
from legal_engine import RetrievalEngine
from legal_generation import build_messages, generate_answer
from legal_loader import load_corpus
from legal_retrieval import LongArticleIndex
from scripts.evaluate_long_context import evaluate

ROOT = Path(__file__).resolve().parents[1]


class LongArticleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = load_corpus(ROOT / 'docs/materials').documents
        cls.passages = chunk_documents(cls.documents)
        cls.index = LongArticleIndex(cls.documents, cls.passages)
        cls.tax = next(d for d in cls.documents if '284.' in d.title)
        cls.vat = next(d for d in cls.documents if '164.' in d.title)

    def seed(self, document, prefix):
        return next(p for p in self.passages if p.document_id == document.document_id
                    and p.text.startswith(prefix))

    def test_frozen_source_completeness(self):
        report = evaluate()
        self.assertEqual((report['passed'], report['total']), (10, 10))
        self.assertEqual((report['evidence_covered'], report['evidence_total']), (31, 31))
        self.assertLessEqual(report['max_context_characters'], 32_000)

    def test_decimal_and_hyphen_clauses_are_siblings(self):
        sections = law_sections(self.tax)
        clauses = {s.number: s for s in sections if s.level == 1}
        self.assertEqual(clauses['4.1'].parent, clauses['4.1-1'].parent)
        self.assertEqual(clauses['1.15'].parent, clauses['1'].parent)
        self.assertLessEqual(clauses['4.1'].end, clauses['4.1-1'].start)
        child = next(s for s in sections if s.level == 2 and s.number == '2'
                     and sections[s.parent].number == '4')
        self.assertEqual(sections[child.parent].level, 1)

    def test_editorial_expiry_belongs_to_following_clause(self):
        sections = law_sections(self.tax)
        clauses = {s.number: s for s in sections if s.level == 1}
        self.assertTrue(any('2027' in self.tax.text[a:b] for a, b in clauses['1.16'].notes))
        self.assertNotIn('Положения пункта 1.16', self.tax.text[clauses['1.15'].start:clauses['1.15'].end])
        self.assertFalse(any('2027' in self.tax.text[a:b] for a, b in clauses['1.15'].notes))

    def test_missing_body_is_not_created_from_editorial_note(self):
        sections = law_sections(self.vat)
        self.assertNotIn('11', [s.number for s in sections if s.level == 1])
        seed = self.seed(self.vat, '10.')
        selected, notes = self.index.expand((seed,), 'Какие условия пункта 11 статьи 164?')
        self.assertTrue(any(n['number'] == '11' and n['document_id'] == self.vat.document_id
                            for n in notes['missing_clause_bodies']))
        note = next(p for p in selected if 'дополнена пунктом 11' in p.text)
        self.assertIn(note.passage_id, notes['editorial_passage_ids'])
        payload = json.loads(build_messages(Query('gap', 'Условия пункта 11?'),
                            {self.vat.document_id: self.vat}, selected, notes)[1]['content'])
        self.assertEqual(next(p for p in payload['context'] if p['passage_id'] == note.passage_id)
                         ['context_type'], 'editorial')

    def test_reverse_restrictions_and_reference_ranges(self):
        seed = self.seed(self.tax, '4.1. Если')
        selected, notes = self.index.expand((seed,), 'Реализация долей участия')
        text = '\n'.join(p.text for p in selected)
        self.assertIn('полученным личным фондом', text)
        self.assertIn('статус иностранного агента', text)
        self.assertFalse(notes['missing_clause_bodies'])
        refs = self.index._references('пунктами 1.14 - 1.16, 4, 4.1 настоящей статьи', 'пункт', 'статьи')
        self.assertTrue(self.index._contains_reference(refs, '1.15'))
        self.assertFalse(self.index._contains_reference(refs, '1.17'))
        self.assertFalse(self.index._contains_reference(('4.1-1',), '4.1'))

    def test_expansion_keeps_original_ids_offsets_and_allowed_document(self):
        seed = self.seed(self.vat, '5) товаров (работ, услуг)')
        selected, _ = self.index.expand((seed,), 'Космическая деятельность')
        original = {p.passage_id: p for p in self.passages}
        self.assertIn(seed, selected)
        self.assertEqual({p.document_id for p in selected}, {self.vat.document_id})
        self.assertEqual(len(selected), len({p.passage_id for p in selected}))
        for p in selected:
            self.assertIs(p, original[p.passage_id])
            p.validate_in(self.vat)
        self.assertLess(sum(len(p.text) for p in selected), len(self.vat.text))

    def test_tight_budget_keeps_seed_and_reports_missing_passages(self):
        seed = self.seed(self.vat, '5) товаров (работ, услуг)')
        selected, notes = self.index.expand((seed,), 'Космическая деятельность', max_chars=len(seed.text))
        self.assertEqual(selected, (seed,))
        self.assertTrue(notes['incomplete_units'])
        self.assertTrue(any(n.get('missing_passage_ids') for n in notes['incomplete_units']))

    def test_concurrent_requests_do_not_mutate_shared_index(self):
        a = self.seed(self.tax, '4.1. Если')
        b = self.seed(self.vat, '5) товаров (работ, услуг)')
        requests = [((a,), 'Доли участия'), ((b,), 'Космическая деятельность')] * 4
        expected = [self.index.expand(*args) for args in requests]
        with ThreadPoolExecutor(max_workers=4) as pool:
            actual = list(pool.map(lambda args: self.index.expand(*args), reversed(requests)))
        self.assertEqual(actual, list(reversed(expected)))

    def test_letter_children_and_multiple_articles_keep_parent_boundaries(self):
        text = ('Статья 1. Первая\r\n\r\n1. Условия\r\n\r\n1) Подпункт\r\n\r\n'
                'а) Первый\r\n\r\nб) Второй\r\n\r\nСтатья 2. Вторая\r\n\r\n1. Иная норма\r\n')
        doc = Document('multi', 'Две статьи', 'multi.txt', text, DocumentKind.LAW)
        sections = law_sections(doc)
        second = next(s for s in sections if s.level == 0 and s.number == '2')
        letter = next(s for s in sections if s.level == 3 and s.number == 'б')
        self.assertLessEqual(letter.end, second.start)
        self.assertEqual(sections[sections[letter.parent].parent].number, '1')
        self.assertEqual(law_sections(replace(doc, kind=DocumentKind.COMPANY)), ())
        self.assertEqual(''.join(p.text for p in chunk_document(doc)), text)

    def test_editorial_detection_does_not_hide_mixed_normative_text(self):
        self.assertTrue(is_editorial_text('Статья 164 дополнена пунктом 11 с 2026 года'))
        self.assertFalse(is_editorial_text('Статья 164 дополнена пунктом 11\n11. Обязательное условие'))
        self.assertFalse(is_editorial_text('Положения настоящего подпункта применяются при условии сертификации.'))

    def test_empty_and_short_documents_are_unchanged(self):
        self.assertEqual(LongArticleIndex((), ()).expand((), 'Вопрос')[0], ())
        short = next(d for d in self.documents if len(d.text) < 1000)
        ps = chunk_document(short)
        self.assertEqual(LongArticleIndex((short,), ps).expand(ps, 'Вопрос')[0], ps)

    def test_explicit_query_scope_is_preserved_by_engine(self):
        class Capture:
            def complete(self, messages, **kwargs):
                self.payload = json.loads(messages[1]['content'])
                raise RuntimeError('capture only')
        client = Capture()
        engine = RetrievalEngine(self.documents, self.passages, client)
        engine.answer(Query('scope', 'Ставка налога на прибыль при реализации долей',
                            document_ids=(self.vat.document_id,)))
        self.assertEqual({p['document_id'] for p in client.payload['context']}, {self.vat.document_id})

    def test_checker_and_repair_receive_identical_structural_context(self):
        seed = self.seed(self.tax, '4.1. Если')
        passages, notes = self.index.expand((seed,), 'Доли участия')
        draft = dict(status='answered', claims=[dict(text='Проверяемая ставка', passage_ids=[seed.passage_id])],
                     missing_information=[], clarification_question=None, reason=None)
        class Client:
            def __init__(self):
                self.payloads = []
                self.steps = iter((draft, {'supported': [False]}, draft, {'supported': [True]}))
            def complete(self, messages, **kwargs):
                self.payloads.append(json.loads(messages[1]['content']))
                return SimpleNamespace(text=json.dumps(next(self.steps)))
        client = Client()
        generate_answer(Query('repair', 'Доли участия'), {self.tax.document_id: self.tax},
                        passages, client, context_notes=notes)
        self.assertEqual(len(client.payloads), 4)
        for payload in client.payloads:
            self.assertEqual(payload['structural_context'], notes)
