"""Hard deadline, live checkpoints and safe worker-failure classification."""

import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch
import zipfile

from legal_batch import BatchError, run_batch

ROOT = Path(__file__).resolve().parents[1]


def crash_after_result(queries, data_dir, deadline, connection):
    connection.send(('row', 0, {'id': queries[0].request_id, 'answer': 'Готовый ответ'}))
    connection.close()
    os._exit(7)


class BatchDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / 'submission.csv'
        with (self.root / 'questions.csv').open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['id', 'question'])
            writer.writerows([(i, 'Какой срок оплаты по договору С-01?')
                              for i in ['ready', 'slow', 'not-started']])
        with zipfile.ZipFile(self.root / 'kb.zip', 'w') as archive:
            archive.writestr('документы компании__Договор С-01.txt',
                             'Договор С-01\n1. Оплата производится в течение 5 дней.\n')

    def rows(self):
        with self.output.open(encoding='utf-8', newline='') as stream:
            return list(csv.DictReader(stream))

    def test_invalid_budgets_cannot_remove_platform_reserve(self):
        for value in (0, -1, 1171, float('inf'), float('nan'), True):
            with self.subTest(value=value), self.assertRaisesRegex(BatchError, 'Бюджет'):
                run_batch(self.root, self.output, timeout_seconds=value)
        self.assertFalse(self.output.exists())

    def test_early_worker_crash_keeps_ready_row_and_is_not_a_timeout(self):
        with patch('legal_batch._batch_worker', crash_after_result):
            with self.assertRaises(BatchError):
                run_batch(self.root, self.output, timeout_seconds=5)
        rows = self.rows()
        self.assertEqual(rows[0], {'id': 'ready', 'answer': 'Готовый ответ'})
        self.assertEqual([r['id'] for r in rows], ['ready', 'slow', 'not-started'])
        self.assertTrue(all('технического сбоя' in r['answer'] for r in rows[1:]))
        self.assertTrue(all('бюджета времени' not in r['answer'] for r in rows))

    def test_missing_configuration_keeps_full_csv_and_fails_honestly(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(BatchError):
            run_batch(self.root, self.output, timeout_seconds=5)
        self.assertEqual(len(self.rows()), 3)
        self.assertTrue(all('технического сбоя' in r['answer'] for r in self.rows()))

    def test_actual_slow_http_preserves_checkpoint_before_global_deadline(self):
        entered, stop = Event(), Event()
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                payload = json.loads(request['messages'][1]['content'])
                query = payload.get('query', payload.get('question'))
                calls.append(query['request_id'])
                if query['request_id'] == 'slow':
                    entered.set()
                    stop.wait(timeout=15)
                    self.close_connection = True
                    return
                if 'claims' in payload:
                    draft = {'supported': [True] * len(payload['claims'])}
                else:
                    p = next(p for p in payload['context'] if '5 дней' in p['text'])
                    draft = {'status': 'answered', 'claims': [{'text': p['text'],
                             'passage_ids': [p['passage_id']]}], 'missing_information': [],
                             'clarification_question': None, 'reason': None}
                body = json.dumps({'choices': [{'message': {'content': json.dumps(draft)},
                                               'finish_reason': 'stop'}]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = {'PATH': os.defpath, 'DATA_DIR': str(self.root),
               'LLM_BASE_URL': f'http://127.0.0.1:{server.server_port}/v1',
               'LLM_API_KEY': 'synthetic-deadline-test', 'LLM_MODEL': 'fixture',
               'ANSWER_MODE': 'structured',  # The mock speaks the claims/verify protocol.
               'MAX_WORKERS': '1',
               'LLM_TIMEOUT_SECONDS': '30', 'LLM_MAX_RETRIES': '0'}
        start = time.monotonic()
        process = subprocess.Popen([sys.executable, str(ROOT / 'solution.py'),
                                    '--timeout-seconds', '6', '--report', str(self.root / 'run.json'),
                                    '--run-mode', 'synthetic'], cwd=self.root, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=os.name == 'posix')
        try:
            self.assertTrue(entered.wait(timeout=8), 'Slow request never reached HTTP proxy')
            # While the second request is still hung, the actual on-disk checkpoint
            # already contains the first answer and every remaining ID.
            # HTTP runs in the worker, CSV writes in the supervisor: entering the
            # next request is not an acknowledgement that queued rows were saved.
            until = min(start + 6, time.monotonic() + 2)
            checkpoint = self.rows()
            while '5 дней' not in checkpoint[0]['answer'] and time.monotonic() < until:
                time.sleep(0.01)
                checkpoint = self.rows()
            self.assertIsNone(process.poll(), 'Checkpoint was not observed while batch was running')
            self.assertIn('5 дней', checkpoint[0]['answer'])
            self.assertEqual([r['id'] for r in checkpoint], ['ready', 'slow', 'not-started'])
            self.assertTrue(all('ещё не завершена' in r['answer'] for r in checkpoint[1:]))
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertLess(time.monotonic() - start, 9)
            final = self.rows()
            self.assertEqual(final[0], checkpoint[0])
            self.assertTrue(all('бюджета времени' in r['answer'] for r in final[1:]))
            self.assertTrue(all(0 < len(r['answer']) <= 10_000 for r in final))
            self.assertEqual(calls, ['ready', 'ready', 'slow'])
            self.assertNotIn(env['LLM_API_KEY'], stdout + stderr)
            report = json.loads((self.root / 'run.json').read_text())
            self.assertEqual(report['batch_status'], 'deadline_exceeded')
            self.assertEqual([r['final_status'] for r in report['requests']],
                             ['answered', 'deadline_exceeded', 'deadline_exceeded'])
            self.assertEqual(report['totals']['calls_started'], 3)
            self.assertEqual(report['totals']['calls_completed'], 2)
            self.assertTrue(report['totals']['usage_is_partial'])
            self.assertIsNone(report['cost_rub'])
        finally:
            if process.poll() is None:
                if os.name == 'posix':
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.communicate()
            stop.set()
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
