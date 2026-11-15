"""Independent output gate must reject structurally valid but unusable submissions."""

import csv
import json
from pathlib import Path
import tempfile
import sys
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts.submission_rules import SubmissionError
from scripts.submission_runtime import run_gate, run_isolated_batch, synthetic_reply, validate_csv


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
                    ('1', 'Технический результат: обработка запроса ещё не завершена.'),
                    ('1', 'По базе знаний к вопросу относится положение — Договор, п. 3.1: «…».')]:
            with self.subTest(length=len(row)):
                self.write([row])
                with self.assertRaises(SubmissionError):
                    validate_csv(self.output, ['1'])

    def test_synthetic_proxy_answers_prose_and_structured_prompts(self):
        from http.server import ThreadingHTTPServer
        from threading import Thread
        import urllib.request
        from scripts.submission_runtime import PROSE_ANSWER, SyntheticProxy

        def ask(port, content):
            body = json.dumps({'messages': [{'role': 'system', 'content': 's'},
                                            {'role': 'user', 'content': content}]}).encode()
            request = urllib.request.Request(f'http://127.0.0.1:{port}/v1/chat/completions', data=body,
                                             headers={'Content-Type': 'application/json'})
            return json.load(urllib.request.urlopen(request, timeout=5))['choices'][0]['message']['content']

        with ThreadingHTTPServer(('127.0.0.1', 0), SyntheticProxy) as server:
            server.calls = 0
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_port
                self.assertEqual(ask(port, 'ДОКУМЕНТЫ КОМПАНИИ\n\nВОПРОС\nКакая плата?'), PROSE_ANSWER)
                structured = json.loads(ask(port, json.dumps({'context': []})))
                self.assertEqual(structured['status'], 'insufficient_evidence')
                self.assertEqual(server.calls, 2)
            finally:
                server.shutdown()
                thread.join()

    def test_wrong_header_fails(self):
        self.write([('1', 'x')], ('answer', 'id'))
        with self.assertRaises(SubmissionError):
            validate_csv(self.output, ['1'])

    def test_synthetic_proxy_accepts_prose_and_structured_prompts(self):
        prose = [{'role': 'system', 'content': 'Тест'},
                 {'role': 'user', 'content': 'Перечень всех документов базы знаний:\n'
                  'ДОКУМЕНТЫ КОМПАНИИ\nТест\nВОПРОС\nЧто делать?'}]
        self.assertTrue(synthetic_reply(prose))
        structured = [{'role': 'system', 'content': 'Тест'},
                      {'role': 'user', 'content': json.dumps({'claims': [1, 2]})}]
        self.assertEqual(json.loads(synthetic_reply(structured))['supported'], [True, True])
        with self.assertRaises(ValueError):
            synthetic_reply([prose[0], {'role': 'user', 'content': 'Перечень всех документов базы знаний:'}])

    def test_developer_environment_cannot_be_reported_as_clean(self):
        # Fails before opening an archive: the project's own .venv is not evidence
        # that the package works with only submission dependencies.
        with self.assertRaises(SubmissionError):
            run_gate(self.output, Path(sys.executable))

    def runtime_inventory(self, version):
        prefix = self.output.parent / 'external-runtime'
        packages = {'pip': '23.0.1', 'httpx': '0.28.1', 'httpcore': '1.0.9',
                    'h11': '0.16.0', 'anyio': '4.16.0', 'idna': '3.20',
                    'certifi': '2026.10.23', 'typing_extensions': '4.16.0'}
        if version == '3.10.22':
            packages['exceptiongroup'] = '1.3.1'
        return {'python': version, 'prefix': str(prefix),
                'base_prefix': str(self.output.parent / 'base-python'),
                'site': [str(prefix / 'lib' / ('python' + version.rsplit('.', 1)[0]) / 'site-packages')],
                'user_site': False, 'packages': packages}

    def test_httpx_runtime_dependencies_are_accepted_on_both_ci_python_versions(self):
        # Representative pip-installed inventory from the failing Python 3.10
        # job, including AnyIO's conditional dependency. Stop at archive checking:
        # this regression tests the runtime preflight, not a mocked CSV success.
        for version in ('3.10.22', '3.12.15'):
            with self.subTest(python=version):
                inspected = SimpleNamespace(stdout=json.dumps(self.runtime_inventory(version)))
                with patch('scripts.submission_runtime.subprocess.run', return_value=inspected), \
                        patch('scripts.submission_runtime.check_submission',
                              side_effect=RuntimeError('archive validation reached')) as archive:
                    with self.assertRaisesRegex(RuntimeError, '^archive validation reached$'):
                        run_gate(self.output, self.output.parent / 'external-runtime/bin/python')
                    archive.assert_called_once()

    def test_conditional_dependencies_do_not_allow_development_packages(self):
        for version in ('3.10.22', '3.12.15'):
            with self.subTest(python=version):
                inventory = self.runtime_inventory(version)
                inventory['packages']['pytest'] = '8.3.5'
                inspected = SimpleNamespace(stdout=json.dumps(inventory))
                with patch('scripts.submission_runtime.subprocess.run', return_value=inspected), \
                        patch('scripts.submission_runtime.check_submission') as archive:
                    with self.assertRaisesRegex(SubmissionError, 'development/undeclared'):
                        run_gate(self.output, self.output.parent / 'external-runtime/bin/python')
                    archive.assert_not_called()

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
