"""Telemetry counts retries/usage faithfully and never records model data or secrets."""

import csv
from dataclasses import replace
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
import zipfile

import httpx

from legal_client import ProxyClient
from legal_batch import BatchError, run_batch
from legal_config import Settings
from legal_contracts import Query
from legal_generation import SYSTEM_PROMPT
from legal_observability import ObservedClient, RunReport, configuration_fingerprint, corpus_fingerprint
from legal_loader import load_corpus
from tests.submission_environment import Proxy

ROOT = Path(__file__).resolve().parents[1]
SECRET = 'synthetic-private-credential'
SETTINGS = Settings('http://synthetic.invalid/v1', SECRET, 'fixture', retry_base_seconds=0, max_retries=1)


class ObservabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def report(self):
        report = RunReport(self.root / 'run.json', output=self.root / 'submission.csv',
                           mode='synthetic', revision='1' * 40, started=time.monotonic())
        report.queries([Query('request-001', 'PRIVATE_QUESTION')])
        return report

    def test_configuration_hash_excludes_credentials_paths_and_network_location(self):
        first = configuration_fingerprint(SETTINGS)
        moved = replace(SETTINGS, api_key='different-private-value', base_url='https://elsewhere.invalid',
                        data_dir=Path('/different/private/path'))
        self.assertEqual(first, configuration_fingerprint(moved))
        self.assertNotEqual(first, configuration_fingerprint(replace(SETTINGS, max_tokens=77)))
        self.assertNotEqual(first, configuration_fingerprint(replace(SETTINGS, model='another-id')))

    def test_corpus_hash_changes_with_source_but_not_zip_order_or_location(self):
        def corpus(path, text, reverse=False):
            path.mkdir()
            entries = [('документы компании__С-01.txt', text), ('законы__Норма.txt', 'Норма права.')]
            with zipfile.ZipFile(path / 'kb.zip', 'w') as archive:
                for name, body in entries[::-1] if reverse else entries:
                    archive.writestr(name, body)
            return load_corpus(path)
        a = corpus(self.root / 'a', 'Условие договора')
        b = corpus(self.root / 'b', 'Условие договора', True)
        c = corpus(self.root / 'c', 'Изменённое условие')
        self.assertEqual(corpus_fingerprint(a), corpus_fingerprint(b))
        self.assertNotEqual(corpus_fingerprint(a), corpus_fingerprint(c))

    def test_retry_is_two_http_attempts_one_logical_call_and_one_reported_usage(self):
        report = self.report()
        events = []
        def emit(event):
            events.append(event)
            report.event(event | {'request_id': 'request-001'})
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(429, text=SECRET) if len(calls) == 1 else httpx.Response(200, json={
                'choices': [{'message': {'content': 'PRIVATE_MODEL_TEXT'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 7, 'completion_tokens': 3, 'total_tokens': 10}})
        with ProxyClient(SETTINGS, transport=httpx.MockTransport(handler), observer=emit) as client:
            result = ObservedClient(client, emit).complete([
                {'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': 'PRIVATE_QUESTION'}])
        self.assertEqual(result.text, 'PRIVATE_MODEL_TEXT')
        report.finish('completed')
        totals = report.data['totals']
        self.assertEqual((totals['calls_started'], totals['http_attempts_started']), (1, 2))
        self.assertEqual(totals['known_usage']['total_tokens'], 10)
        self.assertTrue(totals['usage_is_partial'])  # The failed attempt has no usage.
        serialized = (self.root / 'run.json').read_text()
        for private in (SECRET, 'PRIVATE_MODEL_TEXT', 'PRIVATE_QUESTION', SETTINGS.base_url, SYSTEM_PROMPT):
            self.assertNotIn(private, serialized)

    def test_missing_usage_is_unknown_and_broken_observer_does_not_break_client(self):
        report = self.report()
        def emit(event):
            report.event(event | {'request_id': 'request-001'})
        def broken(event):
            raise OSError(SECRET)
        response = {'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}]}
        with ProxyClient(SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=response)),
                         observer=broken) as client:
            self.assertEqual(ObservedClient(client, emit).complete([{'role': 'user', 'content': 'x'}]).text, 'OK')
        report.finish('completed')
        self.assertIsNone(report.data['totals']['known_usage'])
        self.assertEqual(report.data['totals']['missing_usage'], 1)
        self.assertIsNone(report.data['cost_rub'])

    def test_report_cannot_overwrite_csv_and_failed_write_is_safe(self):
        with self.assertRaises(ValueError):
            RunReport(self.root / 'output.json', output=self.root / 'output.json',
                      mode='synthetic', revision=None, started=time.monotonic())
        report = self.report()
        (self.root / 'run.json').mkdir()
        report.finish('technical_error')
        self.assertFalse(report.saved)

    def test_input_failure_still_saves_safe_error_report(self):
        with self.assertRaises(BatchError):
            run_batch(self.root / 'missing', self.root / 'out.csv', report_path=self.root / 'run.json')
        report = json.loads((self.root / 'run.json').read_text())
        self.assertEqual(report['batch_status'], 'technical_error')
        self.assertEqual(report['totals']['calls_started'], 0)

    def test_batch_budget_is_part_of_configuration_version(self):
        a = self.report()
        b = RunReport(self.root / 'other.json', output=self.root / 'other.csv',
                      mode='synthetic', revision=None, started=time.monotonic(), timeout_seconds=60)
        b.queries([])
        event = {'kind': 'prepared', 'corpus_sha256': 'corpus',
                 'configuration_sha256': configuration_fingerprint(SETTINGS), 'documents': 1, 'passages': 2}
        a.event(event)
        b.event(event)
        self.assertNotEqual(a.data['configuration_sha256'], b.data['configuration_sha256'])

    def test_real_batch_report_is_separate_and_does_not_change_csv(self):
        (self.root / 'questions.csv').write_text('id,question\n001,Срок оплаты по договору С-01? PRIVATE_QUESTION\n')
        with zipfile.ZipFile(self.root / 'kb.zip', 'w') as archive:
            archive.writestr('документы компании__Договор С-01.txt',
                             'Договор С-01\n1. Оплата производится за 5 дней. PRIVATE_DOCUMENT\n')
        server = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = {'PATH': os.defpath, 'DATA_DIR': str(self.root), 'LLM_API_KEY': SECRET,
               'LLM_BASE_URL': f'http://127.0.0.1:{server.server_port}/v1', 'LLM_MODEL': 'fixture',
               'ANSWER_MODE': 'structured'}  # The mock speaks the claims/verify protocol.
        try:
            command = [sys.executable, str(ROOT / 'solution.py')]
            first = subprocess.run(command + ['--report', str(self.root / 'run.json'), '--run-mode', 'synthetic',
                                   '--revision', '1' * 40], cwd=self.root, env=env,
                                   capture_output=True, text=True, timeout=10)
            self.assertEqual(first.returncode, 0, first.stderr)
            original_csv = (self.root / 'submission.csv').read_bytes()
            second = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual((self.root / 'submission.csv').read_bytes(), original_csv)
            (self.root / 'blocked').write_text('not a directory')
            failed_report = subprocess.run(command + ['--report', str(self.root / 'blocked/run.json')],
                cwd=self.root, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(failed_report.returncode, 0, failed_report.stderr)
            self.assertIn('Технический отчёт недоступен', failed_report.stderr)
            self.assertEqual((self.root / 'submission.csv').read_bytes(), original_csv)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        text = (self.root / 'run.json').read_text()
        report = json.loads(text)
        self.assertEqual(report['batch_status'], 'completed')
        self.assertEqual(report['revision'], '1' * 40)
        self.assertEqual(report['totals']['calls_started'], 2)
        self.assertEqual(report['totals']['http_attempts_started'], 2)
        self.assertTrue(report['totals']['usage_is_partial'])
        self.assertTrue(all(k in report['stages_seconds'] for k in ('load_corpus', 'chunk', 'index', 'csv_write')))
        self.assertTrue(report['requests'][0]['csv_checkpointed'])
        for value in (SECRET, env['LLM_BASE_URL'], 'PRIVATE_QUESTION', 'PRIVATE_DOCUMENT'):
            self.assertNotIn(value, text)
        with (self.root / 'submission.csv').open(newline='') as stream:
            self.assertEqual(csv.DictReader(stream).fieldnames, ['id', 'answer'])


if __name__ == '__main__':
    unittest.main()
