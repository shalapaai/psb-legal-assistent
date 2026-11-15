import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
KEY = 'sk-synthetic-failure-key-7f3a'
SERVICE = ('Повторите запрос позже', 'технического сбоя', 'бюджета времени', 'ещё не завершена')
FALLBACK = 'По базе знаний к вопросу относится положение'
RENT = 'Какая арендная плата по договору с ООО «Северный Склад»?'


class FaultyProxy(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        user = request['messages'][1]['content']
        question = user.rsplit('\nВОПРОС\n', 1)[-1]
        self.server.seen.append((self.headers.get('Authorization'), question))
        marker = re.search(r'метка-\w+', question)
        fault = re.search(r'сбой-(\w+)', question)
        fault = fault[1] if fault else None
        if fault == 'зависание':
            self.server.release.wait(timeout=30)
            self.close_connection = True
            return
        if fault in {'401', '429', '500'}:
            self.reply(int(fault), b'{"error": "synthetic"}')
            return
        if fault == 'перегрузка':
            with self.server.lock:
                self.server.overloaded[question] = self.server.overloaded.get(question, 0) + 1
                refused = self.server.overloaded[question] <= 4
            if refused:
                self.reply(503, b'{"error": "synthetic overload"}')
                return
        if fault == 'json':
            self.reply(200, b'<html>not json</html>')
            return
        text = '' if fault == 'пусто' else f'Синтетический ответ {marker[0] if marker else "без метки"}.'
        finish = 'length' if fault == 'обрыв' else 'stop'
        body = {'choices': [{'message': {'content': text}, 'finish_reason': finish}]}
        self.reply(200, json.dumps(body, ensure_ascii=False).encode())

    def reply(self, code, body):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class BatchFailureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        shutil.copyfile(ROOT / 'docs/materials/knowledge-base.zip', self.root / 'knowledge-base.zip')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), FaultyProxy)
        self.server.daemon_threads = True
        self.server.seen, self.server.release = [], Event()
        self.server.overloaded, self.server.lock = {}, Lock()
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.release.set()
            self.server.shutdown()
            thread.join()
            self.server.server_close()
        self.addCleanup(stop)

    def run_batch(self, rows, *, timeout=None, workers='4'):
        with (self.root / 'questions.csv').open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['id', 'question'])
            writer.writerows(rows)
        env = {'PATH': os.defpath, 'DATA_DIR': str(self.root),
               'LLM_BASE_URL': f'http://127.0.0.1:{self.server.server_port}/v1',
               'LLM_API_KEY': KEY, 'LLM_MODEL': 'synthetic-model', 'MAX_WORKERS': workers,
               'LLM_MAX_RETRIES': '1', 'LLM_RETRY_BASE_SECONDS': '0.05',
               'LLM_MAX_RETRY_DELAY_SECONDS': '0.2', 'LLM_TIMEOUT_SECONDS': '30',
               'BATCH_RETRY_WAIT_SECONDS': '0.05', 'PYTHONIOENCODING': 'utf-8'}
        if 'SYSTEMROOT' in os.environ:
            env['SYSTEMROOT'] = os.environ['SYSTEMROOT']
        command = [sys.executable, str(ROOT / 'solution.py'), '--report', str(self.root / 'run.json'),
                   '--run-mode', 'synthetic']
        if timeout:
            command[2:2] = ['--timeout-seconds', str(timeout)]
        started = time.monotonic()
        result = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True, timeout=120)
        self.elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        with (self.root / 'submission.csv').open(encoding='utf-8', newline='') as stream:
            output = list(csv.DictReader(stream))
        for text in (result.stdout, result.stderr, (self.root / 'run.json').read_text(encoding='utf-8'),
                     (self.root / 'submission.csv').read_text(encoding='utf-8')):
            self.assertNotIn(KEY, text)
        return {r['id']: r['answer'] for r in output}, [r['id'] for r in output]

    def test_provider_faults_give_full_csv_without_service_messages(self):
        rows = [('ok1', f'метка-ok1 {RENT}'), ('e401', f'метка-e401 сбой-401 {RENT}'),
                ('e429', f'метка-e429 сбой-429 {RENT}'), ('e500', f'метка-e500 сбой-500 {RENT}'),
                ('json', f'метка-json сбой-json {RENT}'), ('empty', f'метка-empty сбой-пусто {RENT}'),
                ('cut', f'метка-cut сбой-обрыв {RENT}'), ('ok2', f'метка-ok2 {RENT}')]
        answers, order = self.run_batch(rows)
        self.assertEqual(order, [r[0] for r in rows])
        self.assertEqual(answers['ok1'], 'Синтетический ответ метка-ok1.')
        self.assertEqual(answers['ok2'], 'Синтетический ответ метка-ok2.')
        self.assertEqual(answers['cut'], 'Синтетический ответ метка-cut.')
        for request_id in ('e401', 'e429', 'e500', 'json', 'empty'):
            self.assertTrue(answers[request_id].startswith(FALLBACK), (request_id, answers[request_id]))
            self.assertIn('3.', answers[request_id])
        for answer in answers.values():
            self.assertTrue(answer.strip())
            self.assertFalse(any(phrase in answer for phrase in SERVICE), answer)
        self.assertTrue(all(auth == f'Bearer {KEY}' for auth, _ in self.server.seen))

    def test_temporary_overload_is_retried_into_a_real_answer(self):
        rows = [('ok', f'метка-ok {RENT}'), ('busy', f'метка-busy сбой-перегрузка {RENT}'),
                ('dead', f'метка-dead сбой-500 {RENT}')]
        answers, order = self.run_batch(rows)
        self.assertEqual(order, ['ok', 'busy', 'dead'])
        self.assertEqual(answers['ok'], 'Синтетический ответ метка-ok.')
        self.assertEqual(answers['busy'], 'Синтетический ответ метка-busy.')
        self.assertTrue(answers['dead'].startswith(FALLBACK), answers['dead'])
        self.assertGreater(self.server.overloaded[f'метка-busy сбой-перегрузка {RENT}'], 4)

    def test_dialogues_and_reordering_do_not_mix_answers(self):
        rows = [('d1', f'Пользователь: метка-old1 {RENT}\nАссистент: Ответ: метка-old1.\n'
                       f'Пользователь: метка-new1 А до какого числа платить?'),
                ('plain', f'метка-plain {RENT}'),
                ('d2', f'Пользователь: метка-old2 {RENT}\nАссистент: Ответ: метка-old2.\n'
                       f'Пользователь: метка-new2 А пени?')]
        first, _ = self.run_batch(rows)
        second, order = self.run_batch(list(reversed(rows)))
        self.assertEqual(order, ['d2', 'plain', 'd1'])
        self.assertEqual(first, second)
        self.assertEqual(first['d1'], 'Синтетический ответ метка-new1.')
        self.assertEqual(first['d2'], 'Синтетический ответ метка-new2.')
        self.assertEqual(first['plain'], 'Синтетический ответ метка-plain.')

    def test_hung_model_near_deadline_degrades_to_fallback_not_timeout_row(self):
        rows = [('ok', f'метка-ok {RENT}'), ('hang', f'метка-hang сбой-зависание {RENT}'),
                ('after', f'метка-after {RENT}')]
        answers, order = self.run_batch(rows, timeout=25, workers='1')
        self.assertEqual(order, ['ok', 'hang', 'after'])
        self.assertEqual(answers['ok'], 'Синтетический ответ метка-ok.')
        self.assertTrue(answers['hang'].startswith(FALLBACK), answers['hang'])
        self.assertTrue(answers['after'].startswith(FALLBACK), answers['after'])
        self.assertFalse(any(p in a for a in answers.values() for p in SERVICE))
        self.assertLess(self.elapsed, 25)


if __name__ == '__main__':
    unittest.main()
