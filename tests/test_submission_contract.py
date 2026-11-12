"""Independent output gate must reject structurally valid but unusable submissions."""

import csv
from pathlib import Path
import tempfile
import sys
import subprocess
import unittest

from scripts.submission_rules import SubmissionError
from scripts.submission_runtime import run_gate, run_isolated_batch, validate_csv


class SubmissionContractTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / 'submission.csv'

    def write(self, rows, header=('id', 'answer')):
        with self.output.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)

    def test_unicode_csv_roundtrip_and_exact_character_limit(self):
        ids = ['id,1', '"номер"', 'id\n2']
        self.write([(ids[0], 'Ответ, "цитата"\nКириллица 😀'), (ids[1], 'я' * 10000), (ids[2], 'Ответ')])
        report = validate_csv(self.output, ids)
        self.assertEqual(report['rows'], 3)
        self.assertEqual(report['max_answer_characters'], 10000)

    def test_missing_duplicate_unknown_and_reordered_ids_fail(self):
        for rows in [[('1', 'x')], [('1', 'x'), ('1', 'x')],
                     [('1', 'x'), ('3', 'x')], [('2', 'x'), ('1', 'x')]]:
            with self.subTest(rows=rows):
                self.write(rows)
                with self.assertRaises(SubmissionError):
                    validate_csv(self.output, ['1', '2'])

    def test_malformed_empty_oversized_and_technical_answers_fail(self):
        for row in [('1', ''), ('1', '  '), ('1', 'я' * 10001), ('1',), ('1', 'x', 'extra'),
                    ('1', 'Не удалось сформировать проверяемый ответ. Повторите запрос позже.'),
                    ('1', 'Не удалось завершить обработку запроса из-за технического сбоя.'),
                    ('1', 'Не удалось обработать запрос в пределах общего бюджета времени.'),
                    ('1', 'Технический результат: обработка запроса ещё не завершена.')]:
            with self.subTest(length=len(row)):
                self.write([row])
                with self.assertRaises(SubmissionError):
                    validate_csv(self.output, ['1'])

    def test_wrong_header_fails(self):
        self.write([('1', 'x')], ('answer', 'id'))
        with self.assertRaises(SubmissionError):
            validate_csv(self.output, ['1'])

    def test_developer_environment_cannot_be_reported_as_clean(self):
        # Fails before opening an archive: the project's own .venv is not evidence
        # that the package works with only submission dependencies.
        with self.assertRaises(SubmissionError):
            run_gate(self.output, Path(sys.executable))

    def test_unterminated_csv_is_rejected(self):
        self.output.write_text('id,answer\n1,"broken', encoding='utf-8')
        with self.assertRaises(csv.Error):
            validate_csv(self.output, ['1'])

    def test_stalled_process_fails_instead_of_passing_partial_output(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_isolated_batch([sys.executable, '-I', '-c', 'import time; time.sleep(30)'],
                               cwd=self.output.parent, env={}, timeout=0.1)


if __name__ == '__main__':
    unittest.main()
