"""D5-C1: the recorded exception failure must trigger a bounded repair."""

import json
from pathlib import Path
import unittest

from legal_contracts import Query
from legal_prose import APPROVAL_TIMING_NOTE, contradictory_permission
from tests import test_prose as prose_tests


ROOT = Path(__file__).resolve().parents[1]
QUESTION = ('Женщине с ребёнком двух лет хотим назначить испытание на месяц. '
            'Разрешает ли это предоставленная статья 70?')


class CriticalPermissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads((ROOT / 'eval/reports/live-prose-golden-shape.json').read_text())
        cls.recorded = report['answers_new_run2']

    def test_recorded_exception_failure_is_detected_without_changing_other_development_answers(self):
        cases = [json.loads(line) for line in (ROOT / 'eval/cases.jsonl').read_text().splitlines()]
        flagged = [c['case_id'] for c in cases if c['split'] == 'development'
                   and contradictory_permission(self.recorded[c['case_id']], c['question'])]
        self.assertEqual(flagged, ['dev-028'])

    def test_qualified_permission_and_prohibition_questions_are_not_contradictions(self):
        examples = [
            ('Можно установить испытание?', 'Да, если исключений нет. Беременным оно не устанавливается.'),
            ('Можно установить испытание?', 'Да, но при беременности нельзя. Поэтому проверяем исключения.'),
            ('Можно передать помещение?', 'Да, при письменном согласии. Поэтому без него передать нельзя.'),
            ('Можно установить испытание?', 'Да. Фраза «поэтому испытание не назначается» здесь неприменима.'),
            ('Можно не устанавливать испытание?', 'Да, стороны не согласовали условие, поэтому оно не устанавливается.'),
            ('Запрещено ли испытание?', 'Да, действует исключение, поэтому испытание не назначается.'),
            ('Разрешает ли статья испытание?', 'Нет, действует исключение, поэтому испытание не назначается.'),
            ('Какой срок испытания?', 'Да, действует исключение, поэтому испытание не назначается.'),
        ]
        for question, answer in examples:
            with self.subTest(question=question, answer=answer):
                self.assertFalse(contradictory_permission(answer, question))


class CriticalPermissionRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the real corpus setup and the existing transport test double.
        prose_tests.ProseEngineTests.setUpClass()
        cls.harness = prose_tests.ProseEngineTests()
        report = json.loads((ROOT / 'eval/reports/live-prose-golden-shape.json').read_text())
        cls.bad = report['answers_new_run2']['dev-028']
        cls.good = ('Нет. Испытание не устанавливается женщинам, имеющим детей в возрасте до трёх лет; '
                    'ребёнку два года, поэтому назначить испытание на месяц нельзя (ст. 70 ТК РФ).')

    def test_one_repair_keeps_the_confirmed_exception_and_citation(self):
        client = prose_tests.ScriptedClient(self.bad, self.good)
        result = self.harness.engine(client).answer(Query('critical', QUESTION))
        self.assertEqual(result.answer_text, self.good)
        self.assertEqual(len(client.calls), 2)
        self.assertIn('выводом о запрете', client.calls[1]['messages'][-1]['content'])
        self.assertLessEqual(len(result.answer_text), 10_000)

    def test_repair_cannot_introduce_another_contradiction_or_an_invented_number(self):
        for second in (self.bad, self.good + ' Штраф 987654321 рублей.'):
            with self.subTest(second=second):
                client = prose_tests.ScriptedClient(self.bad, second)
                result = self.harness.engine(client).answer(Query('critical', QUESTION))
                self.assertEqual(result.answer_text, self.bad)
                self.assertEqual(len(client.calls), 2)

    def test_repair_failure_preserves_existing_degradation_and_does_not_loop(self):
        client = prose_tests.ScriptedClient(self.bad, RuntimeError('unavailable'))
        result = self.harness.engine(client).answer(Query('critical', QUESTION))
        self.assertEqual(result.answer_text, self.bad)
        self.assertEqual(len(client.calls), 2)

    def test_numeric_repair_cannot_replace_a_consistent_answer_with_a_contradiction(self):
        first = self.good + ' Штраф 987654321 рублей.'
        client = prose_tests.ScriptedClient(first, self.bad)
        result = self.harness.engine(client).answer(Query('critical', QUESTION))
        self.assertEqual(result.answer_text, first)
        self.assertEqual(len(client.calls), 2)

    def test_deadline_reserve_is_respected(self):
        client = prose_tests.ScriptedClient(self.bad)
        result = self.harness.engine(client, clock=lambda: 100.).answer(Query('critical', QUESTION), deadline=130.)
        self.assertEqual(result.answer_text, self.bad)
        self.assertEqual(len(client.calls), 1)

    def test_only_total_approval_questions_get_the_schedule_constraint(self):
        engine = self.harness.engine(prose_tests.ScriptedClient())
        cases = [json.loads(line) for line in (ROOT / 'eval/cases.jsonl').read_text().splitlines()]
        affected = []
        for case in cases:
            if case['split'] != 'development':
                continue
            messages = engine.build_messages(Query(case['case_id'], case['question']), [])
            if APPROVAL_TIMING_NOTE in messages[0]['content']:
                affected.append(case['case_id'])
        self.assertEqual(affected, ['dev-020'])


if __name__ == '__main__':
    unittest.main()
