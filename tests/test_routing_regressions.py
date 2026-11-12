"""Routing boundaries independent of model generation and submission packaging."""

from dataclasses import replace
from pathlib import Path
import unittest

from legal_entities import DocumentIdentityIndex
from legal_contracts import Document, DocumentKind
from legal_history import refers_to_previous
from legal_loader import load_corpus


class RoutingBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = load_corpus(Path(__file__).resolve().parents[1] / 'docs/materials').documents
        cls.index = DocumentIdentityIndex(cls.documents)
        cls.original = next(d for d in cls.documents if 'Договор поставки П-17' in d.source_name)

    def test_unique_short_number_resolves_from_corpus(self):
        result = self.index.resolve('Условия договора П-17?')
        self.assertEqual(result.status, 'exact')
        self.assertIn(self.original.document_id, result.document_ids)

    def test_corpus_contract_without_year_is_not_unknown(self):
        document = Document('yearless', 'Договор С-01', 'документы компании__Договор С-01.txt',
                            'Договор С-01\n1. Оплата за 10 дней.', DocumentKind.COMPANY)
        index = DocumentIdentityIndex((document,))
        result = index.resolve('Срок оплаты по договору С-01?')
        self.assertEqual(result.status, 'exact')
        self.assertEqual(result.document_ids, ('yearless',))
        self.assertEqual(index.resolve('Договор С-02?').status, 'unknown_number')

    def test_yearless_number_does_not_invent_a_missing_year(self):
        document = Document('yearless', 'Договор С-01', 'документы компании__Договор С-01.txt',
                            'Договор С-01\n1. Условия.', DocumentKind.COMPANY)
        index = DocumentIdentityIndex((document,))
        self.assertEqual(index.resolve('Договор С-01/2025?').status, 'unknown_number')

    def test_duplicate_yearless_contract_numbers_require_clarification(self):
        document = Document('yearless', 'Договор С-01', 'документы компании__Договор С-01.txt',
                            'Договор С-01\n1. Условия.', DocumentKind.COMPANY)
        other = replace(document, document_id='other', source_name='документы компании__Другой С-01.txt')
        index = DocumentIdentityIndex((document, other))
        self.assertEqual(index.resolve('Договор С-01?').status, 'ambiguous')
        self.assertEqual(index.resolve('Договор С-01?', ('other',)).document_ids, ('other',))

    def test_short_number_in_comparison_keeps_both_contracts(self):
        result = self.index.resolve('Сравни ПТ-05/2023 и П-17.')
        self.assertEqual(result.status, 'exact')
        self.assertEqual(len(result.candidates), 2)

    def duplicate_index(self):
        future = replace(self.original, document_id='future',
                         source_name='документы компании__П-17-2025.txt',
                         title=self.original.title.replace('/2024', '/2025'),
                         text=self.original.text.replace('/2024', '/2025'))
        return DocumentIdentityIndex(self.documents + (future,))

    def test_short_number_never_guesses_between_years(self):
        result = self.duplicate_index().resolve('Договор П-17?')
        self.assertEqual(result.status, 'ambiguous')
        self.assertEqual(len(result.candidates), 2)

    def test_explicit_year_disambiguates_repeated_short_reference(self):
        result = self.duplicate_index().resolve('П-17/2024, то есть П-17')
        self.assertEqual(result.status, 'exact')
        self.assertNotIn('future', result.document_ids)

    def test_explicit_selection_disambiguates_short_number(self):
        result = self.duplicate_index().resolve('Договор П-17', ('future',))
        self.assertEqual(result.status, 'exact')
        self.assertEqual(result.document_ids, ('future',))

    def test_unknown_short_contract_requires_clarification(self):
        self.assertEqual(self.index.resolve('Договор П-999?').status, 'unknown_number')

    def test_number_and_conflicting_counterparty_are_not_silently_combined(self):
        self.assertEqual(self.index.resolve('П-17 с Альфа-Трейдинг').status, 'conflict')

    def test_letter_number_is_not_an_unknown_contract_number(self):
        result = self.index.resolve('Иностранный договор: нужна проверка по письму К-12?')
        self.assertEqual(result.status, 'unmatched')

    def test_frozen_benchmark_passes_without_dataset_changes(self):
        import json
        from scripts.evaluate_routing import evaluate

        report = evaluate()
        baseline = json.loads((Path(__file__).resolve().parents[1]
                               / 'eval/reports/routing-00-baseline.json').read_text())
        self.assertEqual(report['dataset_sha256'], baseline['dataset_sha256'])
        for name, group in report['groups'].items():
            with self.subTest(group=name):
                self.assertEqual(group['passed'], group['total'])
                self.assertEqual(group['evidence_covered'], group['evidence_total'])
                self.assertEqual(group['forbidden_cases'], 0)

    def test_followups_and_self_contained_topics_are_distinct(self):
        for text in ('А срок оплаты?', 'По самому договору проверь.',
                     'Да. Когда передать его в юротдел?', 'Спецификация подписана 2 октября.'):
            with self.subTest(text=text):
                self.assertTrue(refers_to_previous(text))
        for text in ('Какой срок испытания главного бухгалтера?',
                     'Другой вопрос: что такое налоговая санкция?'):
            with self.subTest(text=text):
                self.assertFalse(refers_to_previous(text))
