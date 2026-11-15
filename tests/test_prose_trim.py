"""Removing what the question did not ask about, one whole sentence at a time."""

import unittest

from legal_contracts import Query
from legal_prose import TRIM_PROMPT, parse_removals, removable_sentences, split_sentences
from tests import test_prose as prose_tests


PACKAGING = ('Пользователь: П-17/2024. Доставка и упаковка уже включены в цену '
             'или их оплачиваем отдельно?')
PACKAGING_ANSWER = (
    'Доставка и упаковка включены в цену товара, отдельно их не оплачивают: цена включает стоимость '
    'упаковки и доставки до склада Покупателя (п. 2.1 договора поставки № П-17/2024). '
    'По дополнительному соглашению № 1 адрес доставки изменён на Московскую область, г. Химки, '
    'ул. Заводская, д. 15, склад № 3, и применяется к партиям, спецификации на которые подписаны '
    'после 1 октября 2024 г.')
PACKAGING_SHORT = PACKAGING_ANSWER[:PACKAGING_ANSWER.index(' По дополнительному')]


class SentenceTests(unittest.TestCase):
    def test_abbreviations_clauses_and_initials_do_not_end_a_sentence(self):
        text = ('Плата — 450 000 рублей (п. 3.1 договора № А-08/2024). Склад: г. Химки, ул. Заводская, '
                'д. 15. Срок по ст. 70 ТК РФ и ч. 2 ст. 9 Закона № 152-ФЗ. Подписал И. И. Иванов. '
                'Адрес изменён с 1 октября 2024 г. Новый адрес применяется к партиям.')
        self.assertEqual(split_sentences(text), [
            'Плата — 450 000 рублей (п. 3.1 договора № А-08/2024).',
            'Склад: г. Химки, ул. Заводская, д. 15.',
            'Срок по ст. 70 ТК РФ и ч. 2 ст. 9 Закона № 152-ФЗ.',
            'Подписал И. И. Иванов.',
            'Адрес изменён с 1 октября 2024 г.',
            'Новый адрес применяется к партиям.',
        ])

    def test_a_parenthesis_after_a_year_continues_the_sentence(self):
        text = 'Применяется после 1 октября 2024 г. (доп. соглашение № 1), а 30.09.2024 не подпадает.'
        self.assertEqual(split_sentences(text), [text])

    def test_the_answer_its_norm_and_corrections_are_never_removable(self):
        sentences = split_sentences(
            'Да. В августе 2024 года действовал регламент 2023 года: свыше 10 000 000 рублей — генеральный '
            'директор (п. 2.4). В редакции от 01.03.2025 порог — 15 000 000 рублей. Согласование идёт в СЭД. '
            'Лимита там нет. Ограничение действует только по П-17/2024. Одних ФИО недостаточно. '
            'Основной порядок — оплата за 45 дней. Оплата по-прежнему 30 дней (п. 4.2). '
            'Расчёт: 200 000 × 0,1% × 200 = 40 000 рублей, однако предел даёт 20 000 рублей.')
        self.assertEqual(removable_sentences(sentences), [3])

    def test_a_refusal_without_a_citation_is_left_whole(self):
        sentences = split_sentences('В базе знаний нет документов о пособиях. За ответом обратитесь к юристу.')
        self.assertEqual(removable_sentences(sentences), [])

    def test_the_second_contract_of_an_ambiguous_question_is_not_removable(self):
        sentences = split_sentences(
            'Зависит от договора. По договору № П-17/2024 с ООО «Альфа-Трейд» оплата — 30 календарных дней '
            '(п. 4.2). По договору № ПТ-05/2023 с ООО «Альфа-Трейдинг» — 45 календарных дней с даты поставки '
            '(п. 4.1). Датой поставки по П-17/2024 считается дата УПД (п. 3.3).')
        self.assertEqual(removable_sentences(sentences), [3])

    def test_a_sentence_from_a_prompt_example_is_not_removable(self):
        sentences = split_sentences(
            'Арендная плата по договору аренды № А-08/2024 с ООО «Северный Склад» — 450 000 рублей в месяц, '
            'включая НДС (п. 3.1). Коммунальные платежи и электроэнергия оплачиваются отдельно по счетам '
            'арендодателя (п. 3.3).')
        self.assertEqual(removable_sentences(sentences), [])

    def test_only_permitted_numbers_are_parsed(self):
        self.assertEqual(parse_removals('Удалить: 2, 3', [1, 2]), {1, 2})
        self.assertEqual(parse_removals('удалить:3\nпотому что 1', [2]), {2})
        self.assertEqual(parse_removals('Удалить: 1, 4', [1]), set())
        self.assertEqual(parse_removals('Удалить: нет', [1]), set())
        self.assertEqual(parse_removals('Предложение 2 лишнее', [1]), set())


class TrimEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prose_tests.ProseEngineTests.setUpClass()
        cls.harness = prose_tests.ProseEngineTests()

    def answer(self, client, question=PACKAGING, **options):
        engine = self.harness.engine(client, trim_extras=True, **options)
        deadline = options.pop('deadline', None)
        return engine.answer(Query('trim', question), deadline=deadline)

    def test_an_unasked_sentence_is_removed_and_nothing_is_rewritten(self):
        client = prose_tests.ScriptedClient(PACKAGING_ANSWER, 'Удалить: 2')
        result = self.answer(client)
        self.assertEqual(result.answer_text, PACKAGING_SHORT)
        self.assertEqual(len(client.calls), 2)
        system, user = (m['content'] for m in client.calls[1]['messages'])
        self.assertEqual(system, TRIM_PROMPT)
        self.assertIn('[2] По дополнительному', user)
        self.assertIn('Разрешено удалить только предложения: 2', user)

    def test_any_doubt_keeps_the_draft(self):
        for reply in ('Удалить: нет', 'Удалить: 1', 'Сократила ответ.', RuntimeError('unavailable')):
            with self.subTest(reply=reply):
                client = prose_tests.ScriptedClient(PACKAGING_ANSWER, reply)
                self.assertEqual(self.answer(client).answer_text, PACKAGING_ANSWER)
                self.assertEqual(len(client.calls), 2)

    def test_no_call_when_nothing_may_be_removed(self):
        for draft in (PACKAGING_SHORT,
                      'Нет. Арендатор не вправе сдавать помещение в субаренду без письменного согласия '
                      'арендодателя (п. 4.2 договора аренды № А-08/2024); устное согласие этому требованию '
                      'не соответствует. Других способов договор не предусматривает.'):
            with self.subTest(draft=draft):
                client = prose_tests.ScriptedClient(draft)
                self.assertEqual(self.answer(client).answer_text, draft)
                self.assertEqual(len(client.calls), 1)

    def test_deadline_reserve_and_switch_skip_the_call(self):
        client = prose_tests.ScriptedClient(PACKAGING_ANSWER)
        engine = self.harness.engine(client, trim_extras=True, clock=lambda: 100.0)
        self.assertEqual(engine.answer(Query('trim', PACKAGING), deadline=130.0).answer_text, PACKAGING_ANSWER)
        self.assertEqual(len(client.calls), 1)
        client = prose_tests.ScriptedClient(PACKAGING_ANSWER)
        engine = self.harness.engine(client)
        self.assertEqual(engine.answer(Query('trim', PACKAGING)).answer_text, PACKAGING_ANSWER)
        self.assertEqual(len(client.calls), 1)


if __name__ == '__main__':
    unittest.main()
