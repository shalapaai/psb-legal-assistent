"""Law answers: amounts written in words, checked calculations, outlines of long articles."""

import unittest

from legal_contracts import Query
from legal_prose import (
    LAW_NOTES_SCOPE, calculated_numbers, law_outline, spelled_numbers, ungrounded_numbers,
)
from tests import test_prose as prose_tests


class SpelledNumberTests(unittest.TestCase):
    def test_amounts_in_words_and_with_scale_words_become_digits(self):
        self.assertEqual(spelled_numbers('на юридических лиц - от трехсот тысяч до семисот тысяч рублей.'),
                         {'300000', '700000'})
        self.assertEqual(spelled_numbers('312 тысяч рублей и 15 процентов суммы, превышающей 2,4 миллиона рублей'),
                         {'312000', '15', '2400000'})
        self.assertEqual(spelled_numbers('ста пятидесяти тысяч; двадцати пяти тысяч'), {'150000', '25000'})

    def test_ordinary_words_are_not_numerals(self):
        self.assertEqual(spelled_numbers('трудовой договор с другом семьи в пятницу'), set())

    def test_a_fine_written_in_words_is_not_an_invented_number(self):
        source = 'влечет наложение административного штрафа на юридических лиц - от трехсот тысяч до семисот тысяч рублей.'
        self.assertEqual(ungrounded_numbers('Штраф для организации — от 300 000 до 700 000 рублей.', source), [])
        self.assertEqual(ungrounded_numbers('Штраф для организации — от 300 000 до 900 000 рублей.', source),
                         ['900000'])


class CalculationTests(unittest.TestCase):
    SOURCE = 'Доход 3 миллиона рублей. 312 тысяч рублей и 15 процентов суммы, превышающей 2,4 миллиона рублей.'

    def test_a_shown_calculation_confirms_its_result(self):
        answer = '3 000 000 − 2 400 000 = 600 000; 312 000 + 15% × 600 000 = 402 000 рублей.'
        self.assertEqual(ungrounded_numbers(answer, self.SOURCE), [])

    def test_wrong_arithmetic_or_an_unconfirmed_operand_confirms_nothing(self):
        self.assertEqual(ungrounded_numbers('312 000 + 15% × 600 000 = 410 000 рублей.', self.SOURCE),
                         ['600000', '410000'])
        self.assertEqual(calculated_numbers('777 777 × 2 = 1 555 554', {'2'}), set())


class LawContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prose_tests.ProseEngineTests.setUpClass()
        cls.harness = prose_tests.ProseEngineTests()

    def test_outline_of_a_long_article_keeps_its_short_general_rule(self):
        vat = next(d for d in self.harness.corpus.documents if 'ст164' in d.source_name)
        outline = law_outline(vat.text)
        self.assertIn('3. Налогообложение производится по налоговой ставке 22 процента', outline)
        self.assertLess(len(outline), 3_000)

    def test_vat_question_sees_the_general_rate_even_when_search_prefers_lists(self):
        engine = self.harness.engine(prose_tests.ScriptedClient())
        query = Query('vat', 'Альфа-Трейд выставил счёт по договору П-17/2024 с НДС 20% за мебель, '
                             'отгруженную в феврале 2026 года. Ставка правильная?')
        user = engine.build_messages(query, engine._law_passages_for(query, None))[1]['content']
        self.assertIn('налоговой ставке 22 процента в случаях, не указанных', user)

    def test_edition_notes_are_scoped_to_their_provisions(self):
        engine = self.harness.engine(prose_tests.ScriptedClient())
        query = Query('vat', 'Альфа-Трейд выставил счёт по договору П-17/2024 с НДС 20% за мебель, '
                             'отгруженную в феврале 2026 года. Ставка правильная?')
        user = engine.build_messages(query, engine._law_passages_for(query, None))[1]['content']
        self.assertIn('в базе нет — по памяти её не восстанавливать', user)
        self.assertIn(LAW_NOTES_SCOPE, user)
        plain = Query('plain', 'Какая арендная плата по договору с ООО «Северный Склад»?')
        self.assertNotIn(LAW_NOTES_SCOPE, engine.build_messages(plain, [])[1]['content'])

    def test_a_regeneration_talking_about_the_check_is_not_accepted(self):
        question = 'Какой штраф для организации за обработку персональных данных без письменного согласия?'
        draft = 'Штраф — от 300 000 до 999 999 рублей (ч. 2 ст. 13.11 КоАП РФ).'
        leaked = 'Размер штрафа назвать не могу. Числа из моего предыдущего ответа в документах не встречаются.'
        client = prose_tests.ScriptedClient(draft, leaked)
        result = self.harness.engine(client).answer(Query('fine', question))
        self.assertEqual(result.answer_text, draft)
        self.assertEqual(len(client.calls), 2)


if __name__ == '__main__':
    unittest.main()
