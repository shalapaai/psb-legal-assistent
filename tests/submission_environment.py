"""Clean-runtime audit with public inputs and a loopback-only model stub."""

import argparse
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread


class Proxy(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        payload = json.loads(request['messages'][1]['content'])
        if 'claims' in payload:
            draft = {'supported': [True] * len(payload['claims'])}
        else:
            passage = min(payload['context'], key=lambda item: len(item['text']))
            draft = {'status': 'answered', 'claims': [{'text': passage['text'],
                'passage_ids': [passage['passage_id']]}], 'missing_information': [],
                'clarification_question': None, 'reason': None}
        body = json.dumps({'choices': [{'message': {'content': json.dumps(draft)},
                                       'finish_reason': 'stop'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--solution', type=Path, required=True)
    parser.add_argument('--materials', type=Path, required=True)
    args = parser.parse_args()
    args.solution = args.solution.resolve()
    args.materials = args.materials.resolve()
    with tempfile.TemporaryDirectory(prefix='psb-environment-') as directory:
        work = Path(directory)
        data = work / 'data'
        data.mkdir()
        shutil.copyfile(args.materials / 'knowledge-base.zip', data / 'knowledge_base.zip')
        shutil.copyfile(args.materials / 'demo_questions.csv', data / 'questions.csv')
        with (data / 'questions.csv').open(encoding='utf-8-sig', newline='') as stream:
            ids = [row['id'] for row in csv.DictReader(stream)]
        with ThreadingHTTPServer(('127.0.0.1', 0), Proxy) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            env = {'PATH': os.defpath, 'DATA_DIR': str(data),
                   'OPENAI_BASE_URL': f'http://127.0.0.1:{server.server_port}/v1',
                   'OPENAI_API_KEY': 'synthetic-audit-only', 'GEN_MODEL': 'synthetic-audit-only'}
            try:
                result = subprocess.run([sys.executable, str(args.solution / 'solution.py')],
                                        cwd=work, env=env, capture_output=True, text=True, timeout=60)
            finally:
                server.shutdown()
                thread.join()
        if result.returncode:
            print(json.dumps({'python': sys.version.split()[0], 'exit_code': result.returncode,
                              'stderr': result.stderr[-2000:]}, ensure_ascii=False))
            return 1
        with (work / 'submission.csv').open(encoding='utf-8', newline='') as stream:
            reader = csv.DictReader(stream)
            assert reader.fieldnames == ['id', 'answer']
            rows = list(reader)
        assert [row['id'] for row in rows] == ids
        assert all(row['answer'].strip() and len(row['answer']) <= 10_000 for row in rows)
        errors = sum(row['answer'].startswith('Не удалось') for row in rows)
        print(json.dumps({'python': sys.version.split()[0], 'questions': len(ids),
                          'rows': len(rows), 'technical_errors': errors, 'proxy': 'synthetic',
                          'legal_quality_evaluated': False}, ensure_ascii=False))
        return int(errors > 0)


if __name__ == '__main__':
    raise SystemExit(main())
