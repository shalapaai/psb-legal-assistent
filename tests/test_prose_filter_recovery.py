from datetime import date
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_contracts import Query
from legal_loader import load_corpus
from legal_prose import ProseEngine


ROOT = Path(__file__).resolve().parents[1]


class ScriptedClient:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def generate(self, messages, *, max_tokens=None, deadline=None):
        self.calls.append(messages)
        return self.replies.pop(0)


class ProseFilterRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)

    def answer(self, question, draft):
        client = ScriptedClient(draft)
        engine = ProseEngine(self.corpus.documents, self.passages, client,
                             today=date(2026, 11, 15))
        result = engine.answer(Query('recovery', question))
        return result.answer_text, client

    def test_bt021_keeps_original_delivery_address_and_applicability(self):
        answer, _ = self.answer(
            'Для партии П-17/2024 спецификация подписана 29.09.2024: какой адрес доставки действует?',
            'Для спецификации от 29.09.2024 действует первоначальный адрес: Москва, ул. Складская, д. 4, стр. 2. '
            'Новый адрес применяется только к спецификациям, подписанным после 1 октября 2024 года '
            '(п. 3.2 договора и допсоглашение № 1).')
        self.assertIn('Москва, ул. Складская, д. 4, стр. 2', answer)
        self.assertIn('после 1 октября 2024 года', answer)

    def test_bt022_keeps_boundary_date_correction(self):
        answer, _ = self.answer(
            'Спецификация П-17/2024 подписана 01.10.2024. Какая редакция адреса применяется?',
            'Новый адрес применяется только к спецификациям, подписанным после 1 октября 2024 года. '
            'Спецификация, подписанная ровно 01.10.2024, этому условию не отвечает; действует прежний адрес: '
            'Москва, ул. Складская, д. 4, стр. 2.')
        self.assertIn('ровно 01.10.2024', answer)
        self.assertIn('Москва, ул. Складская, д. 4, стр. 2', answer)

    def test_bt031_keeps_grounded_calculation_and_cap(self):
        answer, _ = self.answer(
            'По П-17/2024 долг 320 000 рублей, просрочка 45 дней; рассчитай неустойку за оплату и учти предел.',
            'Неустойка составляет 14 400 рублей: 320 000 × 0,1% × 45 дней. Это меньше предела 10% от долга '
            '(32 000 рублей), поэтому ограничение сумму не уменьшает (п. 7.2 П-17/2024).')
        self.assertIn('14 400 рублей', answer)
        self.assertIn('320 000 × 0,1% × 45 дней', answer)
        self.assertIn('32 000 рублей', answer)

    def test_penalty_total_cannot_use_base_times_cap_without_percent_conversion(self):
        answer, _ = self.answer(
            'По П-17/2024 долг 320 000 рублей, просрочка 45 дней; рассчитай неустойку за оплату и учти предел.',
            'Итоговая неустойка составляет 3 200 000 рублей (п. 7.2 П-17/2024).')
        self.assertNotIn('3 200 000 рублей', answer)

    def test_unrelated_amount_is_not_accepted_as_cap_even_near_cap_wording(self):
        answer, _ = self.answer(
            'По П-17/2024 долг 320 000 рублей, просрочка 45 дней; рассчитай неустойку за оплату и учти предел.',
            'Предел неустойки составляет 3 200 000 рублей, а итоговая неустойка — 3 200 000 рублей '
            '(п. 7.2 П-17/2024).')
        self.assertNotIn('3 200 000 рублей', answer)

    def test_cap_amount_is_not_mistaken_for_the_penalty_total(self):
        answer, _ = self.answer(
            'По П-17/2024 долг 320 000 рублей, просрочка 45 дней; рассчитай неустойку за оплату и учти предел.',
            'Неустойка составляет 32 000 рублей при пределе 10% от долга (п. 7.2 П-17/2024).')
        self.assertNotIn('Неустойка составляет 32 000 рублей', answer)

    def test_earlier_cap_phrase_does_not_support_following_penalty_total(self):
        answer, _ = self.answer(
            'По П-17/2024 долг 320 000 рублей, просрочка 45 дней; рассчитай неустойку за оплату и учти предел.',
            'При пределе 10% от долга итоговая неустойка составляет 32 000 рублей (п. 7.2 П-17/2024).')
        self.assertNotIn('итоговая неустойка составляет 32 000 рублей', answer)

    def test_question_rent_premise_does_not_support_the_same_wrong_rent(self):
        answer, _ = self.answer(
            'Правильно ли, что договор А-08/2024 называет арендную плату 520 000 рублей?',
            'По договору А-08/2024 арендная плата составляет 520 000 рублей в месяц (п. 3.1).')
        self.assertNotIn('520 000 рублей', answer)

    def test_bt041_keeps_supported_amount_and_historical_edition(self):
        answer, _ = self.answer(
            'Договор на 14 900 000 рублей подписывают в феврале 2025 года. Кто согласует по порогу суммы?',
            'В феврале 2025 года ещё действовала редакция регламента от 10.01.2023: договоры свыше '
            '10 000 000 рублей одобряет генеральный директор до подписания. Сумма 14 900 000 рублей '
            'превышает этот порог (п. 2.4 старой редакции).')
        self.assertIn('14 900 000 рублей превышает этот порог', answer)

    def test_bt091_keeps_explicit_correction_of_question_premise(self):
        answer, _ = self.answer(
            'Правильно ли, что договор А-08/2024 называет арендную плату 520 000 рублей?',
            'Нет. По п. 3.1 А-08/2024 арендная плата — 450 000 рублей в месяц, включая НДС; '
            'сумма 520 000 рублей в договоре не указана.')
        self.assertIn('Нет', answer)
        self.assertIn('520 000 рублей в договоре не указана', answer)


if __name__ == '__main__':
    unittest.main()
