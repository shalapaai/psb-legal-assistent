"""D2-E1 orchestration outside the ZIP; only loopback synthetic model calls."""

import csv
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
from threading import Thread
import time
import zipfile

if __package__:
    from .check_submission import check_submission
    from .submission_rules import ROOT, SubmissionError
else:
    from check_submission import check_submission
    from submission_rules import ROOT, SubmissionError


PROSE_ANSWER = 'Синтетический ответ проверки упаковки, без юридического содержания.'


class SyntheticProxy(BaseHTTPRequestHandler):
    """Local synthetic provider for prose and structured batch modes."""

    def do_POST(self):
        if self.path != '/v1/chat/completions':
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        response = synthetic_reply(request['messages'])
        self.server.calls += 1
        body = json.dumps({'choices': [{'message': {'content': response},
                                       'finish_reason': 'stop'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def synthetic_reply(messages):
    content = messages[1]['content']
    if 'ДОКУМЕНТЫ КОМПАНИИ' in content and 'ВОПРОС\n' in content:
        return PROSE_ANSWER
    if content.startswith('Перечень всех документов базы знаний:'):
        raise ValueError('Incomplete prose prompt')
    payload = json.loads(content)
    if 'claims' in payload:
        draft = {'supported': [True] * len(payload['claims'])}
    elif payload['context']:
        passage = min(payload['context'], key=lambda item: len(item['text']))
        draft = {'status': 'answered', 'claims': [{'text': passage['text'],
                 'passage_ids': [passage['passage_id']]}], 'missing_information': [],
                 'clarification_question': None, 'reason': None}
    else:
        draft = {'status': 'insufficient_evidence', 'claims': [],
                 'missing_information': ['Нет подходящего фрагмента.'],
                 'clarification_question': None, 'reason': None}
    return json.dumps(draft)


def validate_csv(path: Path, ids: list[str]) -> dict:
    with path.open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != ['id', 'answer']:
            raise SubmissionError('CSV header differs from id,answer')
        rows = list(reader)
    if len(ids) != len(set(ids)) or [r.get('id') for r in rows] != ids:
        raise SubmissionError('CSV IDs missing, duplicated or reordered')
    if any(set(r) != {'id', 'answer'} or not isinstance(r['answer'], str)
           or not r['answer'].strip() or len(r['answer']) > 10_000 for r in rows):
        raise SubmissionError('CSV malformed, empty or over limit')
    errors = sum(r['answer'].startswith((
        'Не удалось сформировать проверяемый ответ.',
        'Не удалось завершить обработку запроса из-за технического сбоя.',
        'Не удалось обработать запрос в пределах общего бюджета времени.',
        'Не удалось обработать запрос из-за технического сбоя.',
        'Технический результат: обработка запроса ещё не завершена.',
        'По базе знаний к вопросу относится положение',
    )) for r in rows)
    if errors:
        raise SubmissionError('Batch silently returned technical errors')
    return {'rows': len(rows), 'all_ids_in_order': True, 'technical_errors': errors,
            'max_answer_characters': max((len(r['answer']) for r in rows), default=0),
            'csv_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def run_isolated_batch(command, *, cwd, env, timeout=90):
    # The solution spawns workers: terminate the whole process group on timeout,
    # otherwise a timed-out gate could leave a model-calling worker running.
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, start_new_session=os.name == 'posix') as process:
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == 'posix':
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.wait()
            raise
        if code:
            raise subprocess.CalledProcessError(code, command)


def run_gate(archive: Path, python: Path) -> dict:
    # Do not resolve the executable symlink: a venv's bin/python points at its base.
    python = python.absolute()
    env = {'PATH': os.defpath}
    if 'SYSTEMROOT' in os.environ:
        env['SYSTEMROOT'] = os.environ['SYSTEMROOT']
    with tempfile.TemporaryDirectory(prefix='psb-flat-gate-') as directory:
        work = Path(directory)
        inspection = subprocess.run([str(python), '-I', '-c',
            'import sys,site,json,importlib.metadata as m; print(json.dumps({'
            '"python":sys.version.split()[0],'
            '"prefix":sys.prefix,"base_prefix":sys.base_prefix,'
            '"site":site.getsitepackages(),"user_site":site.ENABLE_USER_SITE,'
            '"packages":{d.metadata["Name"]:d.version for d in m.distributions()}}))'],
            cwd=work, env=env, capture_output=True, text=True, timeout=20, check=True)
        runtime = json.loads(inspection.stdout)
        prefix = Path(runtime.pop('prefix')).resolve()
        base = Path(runtime.pop('base_prefix')).resolve()
        if prefix == base or prefix.is_relative_to(ROOT) or runtime['user_site']:
            raise SubmissionError('Use a clean virtual environment outside the repository')
        if any(not Path(p).resolve().is_relative_to(prefix) for p in runtime.pop('site')):
            raise SubmissionError('Runtime inherits external site-packages')
        # AnyIO requires this exception-group backport on Python < 3.11.
        allowed = {'pip', 'setuptools', 'wheel', 'httpx', 'httpcore', 'h11',
                   'anyio', 'idna', 'certifi', 'sniffio', 'typing_extensions',
                   'exceptiongroup'}
        if {n.lower().replace('-', '_') for n in runtime['packages']} - allowed:
            raise SubmissionError('Runtime contains development/undeclared packages')
        names = check_submission(archive, python_executable=python)
        payload = work / 'transferred'
        payload.mkdir()
        with zipfile.ZipFile(archive) as package:
            uncompressed_bytes = sum(package.getinfo(n).file_size for n in names)
            # Deliberately model platform transfer: only root Python and requirements.
            for name in names:
                if '/' not in name and (name.endswith('.py') or name == 'requirements.txt'):
                    (payload / name).write_bytes(package.read(name))
        if sorted(p.name for p in payload.iterdir()) != list(names):
            raise SubmissionError('Unexpected platform transfer inventory')
        data = work / 'inputs'
        data.mkdir()
        corpus = ROOT / 'docs/materials/knowledge-base.zip'
        shutil.copyfile(corpus, data / 'knowledge_base.zip')
        source = ROOT / 'docs/materials/demo_questions.csv'
        with source.open(encoding='utf-8-sig', newline='') as stream:
            questions = list(csv.DictReader(stream))
        edge_ids = ['кириллица,запятая', 'id-"кавычки"', 'id\nперенос']
        cases = [('public_demo', questions), ('csv_edges', [dict(questions[0], id=i) for i in edge_ids])]
        results = []
        with ThreadingHTTPServer(('127.0.0.1', 0), SyntheticProxy) as server:
            server.calls = 0
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            env.update({'DATA_DIR': str(data),
                        'OPENAI_BASE_URL': f'http://127.0.0.1:{server.server_port}/v1',
                        'OPENAI_API_KEY': 'synthetic-gate-only', 'GEN_MODEL': 'synthetic-gate-only',
                        'MAX_WORKERS': '1', 'LLM_MAX_RETRIES': '0'})
            try:
                for name, inputs in cases:
                    with (data / 'questions.csv').open('w', encoding='utf-8-sig', newline='') as stream:
                        writer = csv.DictWriter(stream, fieldnames=list(inputs[0]))
                        writer.writeheader()
                        writer.writerows(inputs)
                    output = work / 'submission.csv'
                    output.unlink(missing_ok=True)
                    start = time.monotonic()
                    calls = server.calls
                    # -I excludes cwd, PYTHONPATH and user site. Only the transferred
                    # root is added. Spawned batch workers inherit this sys.path.
                    child = 'import sys,runpy; sys.path.insert(0,sys.argv[1]); sys.argv=[sys.argv[1]+"/solution.py"]; runpy.run_path(sys.argv[0],run_name="__main__")'
                    run_isolated_batch([str(python), '-I', '-B', '-c', child, str(payload)],
                                       cwd=work, env=env)
                    result = validate_csv(output, [q['id'] for q in inputs])
                    results.append({'case': name, 'elapsed_seconds': round(time.monotonic() - start, 3),
                                    'synthetic_model_requests': server.calls - calls, **result})
            finally:
                server.shutdown()
                thread.join()
        if not all(r['synthetic_model_requests'] > 0 for r in results):
            raise SubmissionError('Synthetic HTTP provider was not called')
    return {'task': 'D2-E1', 'passed': True, 'checked_at_utc': datetime.now(timezone.utc).isoformat(),
            'artifact_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
            'artifact_bytes': archive.stat().st_size, 'files': list(names),
            'uncompressed_bytes': uncompressed_bytes,
            'runtime': runtime, 'runtime_outside_repository': True, 'isolated_python': True,
            'working_directory_outside_payload': True, 'credentials_inherited': False,
            'corpus_sha256': hashlib.sha256(corpus.read_bytes()).hexdigest(),
            'public_questions_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'cases': results, 'proxy': 'synthetic_loopback_only', 'live_model_called': False,
            'legal_quality_evaluated': False, 'platform_submission_made': False,
            'limits': 'Size and tested CSV verified; hidden-N time/RAM and platform acceptance not measured.'}
