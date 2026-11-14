"""Scripted monetary penalties against the actual corpus; no model calls."""

from decimal import Decimal
import unittest

from legal_contracts import Message, MessageRole
from tests import test_claim_support


class MoneySupportTests(unittest.TestCase):
    setUpClass = classmethod(test_claim_support.ClaimSupportTests.setUpClass.__func__)
    answer = test_claim_support.ClaimSupportTests.answer

    def question(self, base='200000', days='200', contract='П-17/2024'):
        return (f'Рассчитайте неустойку по договору № {contract}: '
                f'задолженность {base} рублей, просрочка {days} дней.')

    def test_cap_boundaries_and_other_inputs(self):
        for base, days in [('200000', 200), ('137913', 19), ('173921', 100),
                           ('119567', 101), ('12345,67', 17), ('1000,01', 1)]:
            with self.subTest(base=base, days=days):
                amount = Decimal(base.replace(',', '.'))
                total = min(amount * Decimal('.001') * days, amount * Decimal('.1'))
                total = total.quantize(Decimal('.01'))
                reply = f'Неустойка составляет {total} рублей (п. 7.2).'
                result, client = self.answer(self.question(base, str(days)), reply)
                self.assertEqual(result.answer_text, reply)
                self.assertEqual(len(client.calls), 1)

    def test_bare_correct_final_is_preserved(self):
        reply = '20000 рублей (п. 7.2).'
        result, client = self.answer(self.question(), reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_half_kopeck_is_rounded_half_up(self):
        reply = 'Неустойка составляет 0,11 рублей (п. 7.2).'
        result, client = self.answer(self.question('105', '1'), reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_base_sentence_and_neighbor_survive(self):
        reply = ('При задолженности 200000 рублей неустойка составляет 20000 рублей '
                 'за 200 дней (п. 7.2). Ставка — 0,1% за каждый день просрочки (п. 7.2).')
        result, client = self.answer(self.question(), reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_uncapped_rent_and_delivery(self):
        cases = [('А-08/2024', 'задолженность 137913 рублей', '5.1', '41373.90'),
                 ('ПТ-05/2023', 'стоимость непоставленного товара 137913 рублей', '5.1', '20686.95')]
        for contract, basis, point, total in cases:
            with self.subTest(contract=contract):
                question = f'Неустойка по договору № {contract}: {basis}, просрочка 300 дней?'
                reply = f'Неустойка за 300 дней составляет {total} рублей (п. {point}).'
                result, client = self.answer(question, reply)
                self.assertEqual(result.answer_text, reply)
                self.assertEqual(len(client.calls), 1)

    def test_raw_is_only_an_intermediate_result(self):
        reply = ('Неустойка без ограничения — 40000 рублей, '
                 'с учетом предела итоговая неустойка — 20000 рублей (п. 7.2).')
        result, client = self.answer(self.question(), reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)
        result, _ = self.answer(self.question(), 'Неустойка — 40000 рублей (п. 7.2).', near_deadline=True)
        self.assertNotIn('40000', result.answer_text)

    def test_explicit_formula_and_separate_capped_final(self):
        reply = ('Неустойка: 0,1% × 200000 × 200 = 40000 рублей до ограничения, '
                 'итоговая неустойка — 20000 рублей (п. 7.2).')
        result, client = self.answer(self.question(), reply)
        self.assertEqual(result.answer_text, reply)
        self.assertEqual(len(client.calls), 1)

    def test_invalid_claims_are_filtered(self):
        claims = ['До ограничения неустойка 40000 рублей, итоговая неустойка 40000 рублей (п. 7.2).',
                  'Неустойка с пределом 0,1% — 20000 рублей (п. 7.2).',
                  'Неустойка по ставке 10% от задолженности в день — 20000 рублей (п. 7.2).',
                  'Неустойка: 0,1% × 200000 × 201 = 40000 рублей до ограничения (п. 7.2).',
                  'Неустойка — 20001 рублей (п. 7.2).',
                  'Неустойка за 201 день — 20000 рублей (п. 7.2).',
                  'Неустойка за 200 рабочих дней — 20000 рублей (п. 7.2).',
                  'При долге 450000 рублей неустойка — 20000 рублей (п. 7.2).',
                  'Неустойка по ставке 10% — 20000 рублей (п. 7.2).',
                  'Неустойка — 20000 рублей (п. 5.1 договора № ПТ-05/2023).',
                  'Неустойка — 20000 рублей и аренда — 470000 рублей (п. 7.2).',
                  'Неустойка — 20000 рублей и аренда — 20000 рублей (п. 7.2).',
                  'Неустойка — -20000 рублей (п. 7.2).',
                  'Неустойка 20000 рублей и -20000 рублей (п. 7.2).',
                  'Неустойка: -0,1% × 200000 × 200 = 40000 рублей до ограничения, итоговая неустойка — 20000 рублей (п. 7.2).',
                  'Неустойка за -200 дней — 20000 рублей (п. 7.2).',
                  'Неустойка — 20000 рублей (п. 7.1).']
        for claim in claims:
            with self.subTest(claim=claim):
                result, _ = self.answer(self.question(), claim, near_deadline=True)
                self.assertNotEqual(result.answer_text, claim)

    def test_invalid_and_ambiguous_question_inputs_do_not_prove_total(self):
        questions = [self.question('0'), self.question('-200000'), self.question(days='-200'),
                     self.question('9' * 200),
                     self.question().replace('200 дней', '200 месяцев'),
                     self.question().replace('200 дней', '200 рабочих дней'),
                     self.question().replace('П-17/2024', 'неизвестный'),
                     self.question() + ' Другой долг 300000 рублей.',
                     'Рассчитайте неустойку: задолженность 200000 рублей, просрочка 200 дней.']
        for question in questions:
            with self.subTest(question=question):
                result, _ = self.answer(question, 'Неустойка — 20000 рублей.', near_deadline=True)
                self.assertNotEqual(result.answer_text, 'Неустойка — 20000 рублей.')

    def test_assistant_history_does_not_supply_base(self):
        history = (Message(MessageRole.ASSISTANT, 'Задолженность 200000 рублей.'),)
        result, _ = self.answer('Неустойка по договору № П-17/2024 за 200 дней?',
                                'Неустойка — 20000 рублей.', history=history, near_deadline=True)
        self.assertNotEqual(result.answer_text, 'Неустойка — 20000 рублей.')

    def test_failure_preserves_supported_neighbor_and_existing_repair_limit(self):
        result, client = self.answer(self.question(),
                                     'Неустойка — 20001 рублей. Ставка — 0,1% (п. 7.2).',
                                     RuntimeError('offline'))
        self.assertEqual(result.answer_text, 'Ставка — 0,1% (п. 7.2).')
        self.assertEqual(len(client.calls), 2)


if __name__ == '__main__':
    unittest.main()
