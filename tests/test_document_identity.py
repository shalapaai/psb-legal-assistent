from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_chunks import chunk_documents
from legal_contracts import AnswerStatus, Document, DocumentKind, Message, MessageRole, Query
from legal_engine import RetrievalEngine
from legal_entities import DocumentIdentityIndex
from legal_loader import load_corpus

ROOT = Path(__file__).resolve().parents[1]


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.index = DocumentIdentityIndex(cls.corpus.documents)

    def query(self, text):
        return Query('unrelated-id', text)

    def test_primary_contract_numbers_and_legal_names_come_from_source(self):
        identities = self.index.identities
        self.assertEqual(len(identities), 3)
        trade = next(i for i in identities if 'п-17/2024' in i.numbers)
        self.assertIn('Альфа-Трейд', trade.party_names)
        self.assertIn('Меридиан', trade.party_names)
        self.assertNotIn('пт-05/2023', trade.numbers)

    def test_exact_names_and_numbers_do_not_mix_similar_suppliers(self):
        for text, expected, excluded in [('П-17/2024', 'Альфа-Трейд.txt', 'Альфа-Трейдинг.txt'),
                                         ('ООО «Альфа-Трейдинг»', 'Альфа-Трейдинг.txt', 'Альфа-Трейд.txt'),
                                         ('с Альфа-Трейд', 'Альфа-Трейд.txt', 'Альфа-Трейдинг.txt')]:
            result = self.index.resolve(text)
            self.assertEqual(result.status, 'exact')
            names = [d.source_name for d in self.corpus.documents if d.document_id in result.document_ids]
            self.assertTrue(any(n.endswith(expected) for n in names))
            self.assertFalse(any(n.endswith(excluded) for n in names))

    def test_ambiguous_alias_and_russian_inflection_need_clarification(self):
        for text in ('Какой срок оплаты с Альфой?', 'Гарантия у Альфы', 'Договор с «Альфа»'):
            result = self.index.resolve(text)
            self.assertEqual(result.status, 'ambiguous')
            self.assertEqual(len(result.candidates), 2)

    def test_number_disambiguates_short_name_and_conflict_is_explicit(self):
        self.assertEqual(self.index.resolve('Альфа П-17/2024').status, 'exact')
        self.assertEqual(self.index.resolve('Договор П-17/2024 с Альфа-Трейдинг').status, 'conflict')
        self.assertEqual(self.index.resolve('Договор П-999/2024').status, 'unknown_number')

    def test_user_history_is_used_without_trusting_assistant_or_old_selection(self):
        query = Query('history', 'А срок оплаты?', history=(
            Message(MessageRole.USER, 'П-17/2024'),
            Message(MessageRole.ASSISTANT, 'Ошибочно: ПТ-05/2023'),))
        result = self.index.resolve_query(query)
        self.assertEqual(result.status, 'exact')
        latest = self.index.resolve_query(replace(query, question='Теперь ПТ-05/2023'))
        self.assertFalse(set(latest.document_ids) & set(result.document_ids))
        self.assertEqual(self.index.resolve_query(self.query('А срок оплаты?')).status, 'unmatched')

    def test_number_in_body_does_not_relabel_another_contract(self):
        docs = list(self.corpus.documents)
        target = next(i for i,d in enumerate(docs) if 'ПТ-05-2023' in d.source_name)
        docs[target] = replace(docs[target], text=docs[target].text + '\nСсылка на П-17/2024.')
        index = DocumentIdentityIndex(docs)
        self.assertNotIn(docs[target].document_id, index.resolve('П-17/2024').document_ids)

    def test_generic_company_query_does_not_resolve_to_arbitrary_contract(self):
        self.assertEqual(self.index.resolve('Порядок согласования в ООО «Меридиан»').status, 'unmatched')

    def test_identity_works_without_filename_company_name(self):
        d = Document('arbitrary-id', 'Договор', 'документы компании__unknown.txt',
                     'ДОГОВОР № Б-12/2025\nООО «Бета-Тех»\n1. Предмет\nТекст', DocumentKind.COMPANY)
        index = DocumentIdentityIndex([d])
        self.assertEqual(index.resolve('Бета-Тех').document_ids, ('arbitrary-id',))
        self.assertEqual(index.resolve('Б–12–2025').document_ids, ('arbitrary-id',))

    def test_engine_never_calls_model_for_ambiguous_or_conflicting_identity(self):
        class NoModel:
            def complete(self, *args, **kwargs):
                raise AssertionError('Model must not be called')
        engine = RetrievalEngine(self.corpus.documents, self.passages, NoModel())
        for text in ('Срок оплаты с Альфой?', 'Договор П-17/2024 с Альфа-Трейдинг'):
            result = engine.answer(self.query(text))
            self.assertEqual(result.status, AnswerStatus.CLARIFICATION)
            self.assertFalse(result.claims)
            self.assertFalse(result.sources)
            self.assertIn('П-17/2024', result.answer_text)
            self.assertIn('ПТ-05/2023', result.answer_text)

    def test_engine_context_respects_exact_identity_and_keeps_amendment(self):
        calls = []
        class Client:
            def complete(self, messages, *, deadline=None):
                payload = json.loads(messages[1]['content'])
                if 'claims' in payload:
                    return SimpleNamespace(text=json.dumps({'supported': [True] * len(payload['claims'])}))
                calls.append(payload)
                return SimpleNamespace(text=json.dumps({'status':'insufficient_evidence','claims':[],
                    'missing_information':['Тестовый ответ.'],'clarification_question':None,'reason':None}))
        engine = RetrievalEngine(self.corpus.documents, self.passages, Client())
        engine.answer(self.query('П-17/2024 срок оплаты'))
        names = [p['document']['source_name'] for p in calls[0]['context']]
        self.assertTrue(any('Доп соглашение' in name for name in names))
        self.assertFalse(any('Альфа-Трейдинг' in name or 'Северный Склад' in name for name in names))
        engine.answer(self.query('ПТ-05/2023 срок оплаты'))
        self.assertTrue(all('ПТ-05-2023' in p['document']['source_name'] for p in calls[1]['context']))

    def test_explicit_document_selection_disambiguates_and_rejects_conflicting_name(self):
        trade = next(i for i in self.index.identities if 'п-17/2024' in i.numbers)
        result = self.index.resolve('Оплата с Альфой', (trade.document_id,))
        self.assertEqual(result.status, 'exact')
        self.assertEqual(result.document_ids, (trade.document_id,))
        conflict = self.index.resolve('Альфа-Трейдинг', (trade.document_id,))
        self.assertEqual(conflict.status, 'conflict')

    def test_explicit_comparison_keeps_both_identified_contracts(self):
        result = self.index.resolve('Сравни П-17/2024 и ПТ-05/2023')
        self.assertEqual(result.status, 'exact')
        self.assertEqual(len(result.candidates), 2)
