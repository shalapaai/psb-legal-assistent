"""Reproduce review findings on trusted corpus, including fail-closed counterexamples."""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_chunks import chunk_documents
from legal_contracts import AnswerStatus, Document, DocumentKind, Passage, Query
from legal_generation import generate_answer
from legal_loader import load_corpus

ROOT = Path(__file__).resolve().parents[1]


def draft(text=None, pid=None, **fields):
    return {'status': 'answered', 'claims': [] if text is None else [{'text': text, 'passage_ids': [pid]}],
            'missing_information': [], 'clarification_question': None, 'reason': None} | fields


class Client:
    def __init__(self, initial, *, repaired=None, public_verdict=True, legacy_empty=False):
        self.initial, self.repaired = initial, repaired
        self.public_verdict, self.legacy_empty = public_verdict, legacy_empty
        self.calls = []

    def complete(self, messages, *, deadline=None):
        data = json.loads(messages[1]['content'])
        self.calls.append((data, deadline))
        if 'claims' in data:
            flags = [self.public_verdict if item.get('unit_type') == 'public_fields' else True
                     for item in data['claims']]
            if self.legacy_empty:
                flags = []
            # A repaired public question receives its own new verdict.
            if self.repaired is not None and len(self.calls) == 4:
                flags = [True] * len(data['claims'])
            result = {'supported': flags}
        else:
            result = self.repaired if 'previous_draft' in data and self.repaired is not None else self.initial
        return SimpleNamespace(text=json.dumps(result, ensure_ascii=False))


class ReviewValidationFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        corpus = load_corpus(ROOT / 'docs/materials')
        cls.documents = {d.document_id: d for d in corpus.documents}
        passages = chunk_documents(corpus.documents)
        cls.probation = next(p for p in passages if 'шести месяцев' in p.text)
        cls.penalty = next(p for p in passages if p.text.startswith('7.1.')
                           and 'П-17-2024' in cls.documents[p.document_id].source_name)

    def generate(self, value, passage=None, *, question='Каковы условия договора?', **client_options):
        passage = passage or self.penalty
        client = Client(value, **client_options)
        result = generate_answer(Query('review', question), self.documents, [passage], client, deadline=12345)
        return result, client

    def assertWithheld(self, result, text):
        """The contradicted claim is dropped, not published and not a service error."""
        self.assertEqual(result.status, AnswerStatus.INSUFFICIENT_EVIDENCE)
        self.assertFalse(result.claims)
        self.assertFalse(result.sources)
        self.assertNotIn(text, result.answer_text)

    def test_spelled_source_duration_accepts_equivalent_digits_on_actual_probation_clause(self):
        result, client = self.generate(draft('Срок испытания главного бухгалтера не может превышать 6 месяцев.',
            self.probation.passage_id), self.probation, question='Максимальный срок испытания главного бухгалтера?')
        self.assertEqual(result.status, AnswerStatus.ANSWERED)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(result.sources[0].quote, self.probation.text)

    def test_composite_numbers_and_year_conversion_preserve_units(self):
        for source, answer in [('Срок — двадцать один рабочий день.', 'Срок — 21 рабочий день.'),
                               ('Гарантия — двадцать четыре месяца.', 'Гарантия — два года.'),
                               ('Срок — сто двадцать три календарных дня.', 'Срок — 123 календарных дня.')]:
            with self.subTest(source=source):
                doc = Document('test', 'Условие', 'rule.txt', source, DocumentKind.COMPANY)
                p = Passage('test-p', doc.document_id, source, 0, len(source))
                result = generate_answer(Query('words', 'Какой срок?'), {'test': doc}, [p], Client(draft(answer, p.passage_id)))
                self.assertEqual(result.status, AnswerStatus.ANSWERED)

    def test_words_do_not_allow_wrong_values_units_or_arithmetic_decoys(self):
        source = 'Оплата в течение тридцати календарных дней.'
        doc = Document('test', 'Условие', 'rule.txt', source, DocumentKind.COMPANY)
        p = Passage('test-p', doc.document_id, source, 0, len(source))
        for text in ('Оплата за 900 календарных дней.', 'Оплата за тридцать рабочих дней.',
                     'Оплата за 900 дней, поскольку 1+1=2.'):
            with self.subTest(text=text):
                result = generate_answer(Query('bad', 'Когда оплатить?'), {'test': doc}, [p], Client(draft(text, p.passage_id)))
                self.assertWithheld(result, text)

    def test_spelled_duration_keeps_the_same_start_event_guard(self):
        source = 'Покупатель оплачивает в течение пяти дней с даты подписания договора.'
        doc = Document('test', 'Условие', 'rule.txt', source, DocumentKind.COMPANY)
        p = Passage('test-p', doc.document_id, source, 0, len(source))
        text = 'Покупатель оплачивает в течение 5 дней с даты подписания УПД.'
        result = generate_answer(Query('bad-anchor', 'Когда оплатить?'), {'test': doc}, [p], Client(draft(text, p.passage_id)))
        self.assertWithheld(result, text)

    def test_unverified_question_and_missing_information_never_reach_output(self):
        for status in ('clarification', 'insufficient_evidence', 'partial'):
            with self.subTest(status=status):
                value = draft(self.penalty.text, self.penalty.passage_id) if status == 'partial' else draft()
                value.update(status=status, missing_information=['Сначала оплатите 50% в день.'],
                             clarification_question='Уточните номер договора; ставка всегда 50% в день.'
                             if status != 'insufficient_evidence' else None)
                result, client = self.generate(value, public_verdict=False)
                # Rejected public fields are dropped; a verified claim survives.
                expected = AnswerStatus.PARTIAL if status == 'partial' else AnswerStatus.INSUFFICIENT_EVIDENCE
                self.assertEqual(result.status, expected)
                self.assertIsNone(result.clarification_question)
                self.assertNotIn('50%', result.answer_text)
                self.assertEqual(len(client.calls), 4)
                self.assertTrue(client.calls[2][0]['public_fields_rejected'])
                self.assertTrue(all(deadline == 12345 for _, deadline in client.calls))

    def test_safe_public_fields_are_checked_and_can_be_repaired(self):
        bad = draft(status='clarification', missing_information=['Нужен номер.'],
                    clarification_question='Уточните номер, неустойка 50% в день.')
        good = draft(status='clarification', missing_information=['Номер договора не указан.'],
                     clarification_question='Какой номер договора?')
        result, client = self.generate(bad, repaired=good, public_verdict=False)
        self.assertEqual(result.status, AnswerStatus.CLARIFICATION)
        self.assertEqual(result.clarification_question, good['clarification_question'])
        self.assertNotIn('50%', result.answer_text)
        self.assertEqual(len(client.calls), 4)
        result, client = self.generate(good)
        self.assertEqual(result.status, AnswerStatus.CLARIFICATION)
        self.assertEqual(len(client.calls), 2)

    def test_empty_legacy_verdict_does_not_approve_unchecked_public_fields(self):
        value = draft(status='insufficient_evidence', missing_information=['Неизвестный факт.'])
        result, client = self.generate(value, legacy_empty=True)
        self.assertEqual(result.status, AnswerStatus.TECHNICAL_ERROR)
        self.assertEqual(len(client.calls), 2)

    def calculated(self):
        return ('Неустойка за десять дней просрочки поставки по П-17/2024 составляет 1% '
                'от стоимости непоставленного товара (0,1% × 10 = 1%), но не более 10% от той же стоимости.')

    def test_correct_penalty_calculation_is_not_mistaken_for_new_daily_rate(self):
        result, client = self.generate(draft(self.calculated(), self.penalty.passage_id),
            question='Неустойка за десять дней просрочки поставки по П-17/2024?')
        self.assertEqual(result.status, AnswerStatus.ANSWERED)
        self.assertEqual(len(client.calls), 2)
        self.assertIn('1%', result.answer_text)

    def test_total_can_be_verified_without_printing_an_equation(self):
        text = self.calculated().replace(' (0,1% × 10 = 1%)', '')
        result, client = self.generate(draft(text, self.penalty.passage_id),
            question='Неустойка за десять дней просрочки поставки по П-17/2024?')
        self.assertEqual(result.status, AnswerStatus.ANSWERED)
        self.assertEqual(len(client.calls), 2)

    def test_daily_rate_cannot_be_laundered_as_a_total_without_equation(self):
        text = self.calculated().replace(' (0,1% × 10 = 1%)', '').replace('составляет 1%', 'ставка составляет 1% за день')
        result, _ = self.generate(draft(text, self.penalty.passage_id),
            question='Неустойка за десять дней просрочки поставки по П-17/2024?')
        self.assertWithheld(result, text)

    def test_bad_calculations_do_not_bypass_rate_base_period_or_cap_guards(self):
        for text in (self.calculated().replace('× 10 = 1%', '× 10 = 2%'),
                     self.calculated().replace('× 10 = 1%', '× 11 = 1%'),
                     self.calculated().replace('1% от стоимости непоставленного товара', '1% от цены всего договора'),
                     self.calculated().replace('составляет 1%', 'ставка составляет 1% за день'),
                     self.calculated().replace('0,1% × 10', '0,2% × 10'),
                     self.calculated().replace(', но не более 10% от той же стоимости', '')):
            with self.subTest(text=text):
                result, _ = self.generate(draft(text, self.penalty.passage_id),
                    question='Неустойка за десять дней просрочки поставки по П-17/2024?')
                self.assertWithheld(result, text)


if __name__ == '__main__':
    unittest.main()
