"""Conservative prose claim support, with scripted replies and real source text."""

from datetime import date
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_contracts import AnswerStatus, Message, MessageRole, Query
from legal_loader import load_corpus
from legal_prose import ProseEngine
from tests.test_prose import ScriptedClient


class ClaimSupportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = load_corpus(Path(__file__).resolve().parents[1] / 'docs/materials').documents
        cls.passages = chunk_documents(cls.documents)

    def answer(self, question, *replies, history=(), near_deadline=False):
        client = ScriptedClient(*replies)
        engine = ProseEngine(self.documents, self.passages, client,
                             today=date(2026, 11, 14), clock=lambda: 1000.0)
        result = engine.answer(Query('unrelated-id', question, history=history),
                               deadline=1030.0 if near_deadline else None)
        return result, client

    def test_repeated_invented_amount_never_survives_repair(self):
        result, client = self.answer('Какая арендная плата?',
                                     'Плата 470 000 рублей.', 'Плата 470 000 рублей.')
        self.assertNotIn('470', result.answer_text)
        self.assertIn('«', result.answer_text)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(result.status, AnswerStatus.ANSWERED)

    def test_failed_repair_preserves_supported_sentence(self):
        result, client = self.answer('Какая арендная плата?',
                                     'Плата 450 000 рублей. Штраф 470 000 рублей.', RuntimeError('offline'))
        self.assertEqual(result.answer_text, 'Плата 450 000 рублей.')
        self.assertEqual(len(client.calls), 2)

    def test_deadline_still_filters_only_unsupported_sentence(self):
        result, client = self.answer('Какая арендная плата?',
                                     'Плата 450 000 рублей. Штраф 470 000 рублей.', near_deadline=True)
        self.assertEqual(result.answer_text, 'Плата 450 000 рублей.')
        self.assertEqual(len(client.calls), 1)

    def test_question_amount_is_not_evidence_for_rent(self):
        result, _ = self.answer('Правда ли аренда стоит 470 000 рублей?',
                                 'Плата составляет 470 000 рублей.', near_deadline=True)
        self.assertNotIn('470', result.answer_text)
        self.assertIn('«', result.answer_text)

    def test_history_amount_is_not_evidence_for_rent(self):
        history = (Message(MessageRole.ASSISTANT, 'Плата 470 000 рублей.'),)
        result, _ = self.answer('Какая арендная плата?', 'Плата 470 000 рублей.',
                                 history=history, near_deadline=True)
        self.assertNotIn('470', result.answer_text)

    def test_single_digit_and_spelled_duration_are_checked(self):
        for duration in ('4 рабочих дня', 'четыре рабочих дня'):
            with self.subTest(duration=duration):
                result, _ = self.answer('На какой срок выдаётся оригинал договора?',
                                         f'Оригинал можно выдать на {duration}.', near_deadline=True)
                self.assertNotIn(f'выдать на {duration}', result.answer_text)
                self.assertIn('«', result.answer_text)

    def test_calendar_and_working_days_are_not_interchangeable(self):
        result, _ = self.answer('Срок проверки качества по договору с ООО «Альфа-Трейд»?',
                                 'Качество проверяют в течение 5 календарных дней (п. 6.1).',
                                 near_deadline=True)
        self.assertNotIn('5 календарных', result.answer_text)

    def test_other_counterparty_number_is_not_evidence(self):
        result, _ = self.answer('Срок оплаты по договору с ООО «Альфа-Трейд»?',
                                 'Оплатить нужно в течение 45 календарных дней.', near_deadline=True)
        self.assertNotIn('45 календарных', result.answer_text)

    def test_other_contract_citation_cannot_supply_evidence(self):
        result, _ = self.answer('Срок оплаты по договору с ООО «Альфа-Трейд»?',
                                 'Оплатить нужно в течение 45 календарных дней '
                                 '(п. 4.1 договора № ПТ-05/2023).', near_deadline=True)
        self.assertNotIn('45 календарных', result.answer_text)

    def test_subject_and_citation_conflict_is_filtered(self):
        result, _ = self.answer('Срок оплаты?',
                                 'По договору с ООО «Альфа-Трейд» оплата в течение 45 календарных дней '
                                 '(п. 4.1 договора № ПТ-05/2023).', near_deadline=True)
        self.assertNotIn('45 календарных', result.answer_text)

    def test_cited_clause_limits_number_support(self):
        result, _ = self.answer('Срок проверки качества по договору с ООО «Альфа-Трейд»?',
                                 'Качество проверяют в течение 10 рабочих дней (п. 6.1).',
                                 near_deadline=True)
        self.assertNotIn('10 рабочих', result.answer_text)

    def test_false_amount_premise_can_be_corrected(self):
        reply = 'Плата 450 000 рублей, а не 500 000 рублей (п. 3.1).'
        result, client = self.answer('Почему арендная плата 500 000 рублей?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_no_does_not_turn_a_repeated_false_amount_into_a_refutation(self):
        result, _ = self.answer('Правда ли плата составляет 470 000 рублей?',
                                 'Нет, плата составляет 470 000 рублей.', near_deadline=True)
        self.assertNotIn('470', result.answer_text)

    def test_missing_documents_do_not_confirm_a_later_affirmative_amount(self):
        result, client = self.answer('Правда ли аренда 470 000 рублей?',
                                     'Нет документов об изменении платы, плата составляет 470 000 рублей.',
                                     'Нет документов об изменении платы, плата составляет 470 000 рублей.')
        self.assertNotIn('470', result.answer_text)
        self.assertIn('«', result.answer_text)
        self.assertEqual(len(client.calls), 2)

    def test_explicit_retrieved_law_remains_available_with_a_company_subject(self):
        reply = ('Максимальный срок испытания для главного бухгалтера — шесть месяцев '
                 '(ст. 70 ТК РФ).')
        result, client = self.answer('Можно ли по договору с ООО «Альфа-Трейд» установить '
                                     'главному бухгалтеру испытание по ст. 70 ТК РФ?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_false_duration_premise_can_be_refuted_in_separate_sentence(self):
        reply = ('На четыре рабочих дня выдать нельзя. '
                 'Выдача оригиналов производится на срок не более 3 рабочих дней.')
        result, client = self.answer('Можно выдать оригинал на четыре рабочих дня?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_hypothetical_contract_amount_remains_an_input(self):
        reply = ('Для договора на 12 млн рублей в августе 2024 года требовалось одобрение директора. '
                 'Порог составлял 10 000 000 рублей (п. 2.4).')
        result, client = self.answer('Нужно ли одобрение для договора на 12 млн рублей в августе 2024 года?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_supported_percent_does_not_trigger_repair(self):
        reply = 'Арендодатель может увеличить плату не более чем на 7% (п. 3.4).'
        result, client = self.answer('На сколько можно увеличить аренду?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_explicit_checked_calculation_does_not_trigger_repair(self):
        reply = 'Пени за 30 дней: 0,1% × 30 = 3% (п. 5.1 договора аренды № А-08/2024).'
        result, client = self.answer('Какие пени по аренде за 30 дней просрочки?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_incorrect_calculation_is_withheld(self):
        result, _ = self.answer('Какие пени по аренде за 30 дней просрочки?',
                                 'Пени за 30 дней: 0,1% × 30 = 8% (п. 5.1).', near_deadline=True)
        self.assertNotIn('= 8%', result.answer_text)

    def test_daily_penalty_calculation_cannot_exceed_the_contract_cap(self):
        result, _ = self.answer('Какую неустойку можно взыскать по договору с ООО «Альфа-Трейд» '
                                 'за 200 дней просрочки поставки?',
                                 'За 200 дней просрочки неустойка составляет 0,1% × 200 = 20% '
                                 'стоимости непоставленного товара (п. 7.1).', near_deadline=True)
        self.assertNotIn('= 20%', result.answer_text)
        self.assertIn('«', result.answer_text)

    def test_question_period_is_preserved_in_a_supported_capped_penalty_answer(self):
        reply = ('За 200 дней просрочки неустойка ограничена 10% стоимости непоставленного товара '
                 '(п. 7.1).')
        result, client = self.answer('Какую неустойку можно взыскать по договору с ООО «Альфа-Трейд» '
                                     'за 200 дней просрочки поставки?', reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_orphan_yes_is_replaced_by_extractive_answer(self):
        result, _ = self.answer('Арендная плата 470 000 рублей?',
                                 'Да. Плата 470 000 рублей.', near_deadline=True)
        self.assertIn('«', result.answer_text)
        self.assertNotEqual(result.answer_text, 'Да.')


if __name__ == '__main__':
    unittest.main()
