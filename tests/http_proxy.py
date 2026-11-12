"""Offline HTTP completer for the Compose smoke; never part of the runtime image."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/v1/chat/completions':
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        payload = json.loads(request['messages'][1]['content'])
        checking = 'claims' in payload
        # Technical browser tests can cite the engine's preferred historical
        # edition without pretending this synthetic provider is a legal oracle.
        preferred = {item['document_id'] for item in payload.get('temporal_context', {}).get('preferred_company_editions', [])}
        candidates = [p for p in payload['context'] if p['document_id'] in preferred] or payload['context']
        passage = next((p for p in candidates if '4.3' in (p['locator'] or '')), candidates[0])
        draft = {'status': 'answered', 'claims': [{'text': passage['text'],
                 'passage_ids': [passage['passage_id']]}], 'missing_information': [],
                 'clarification_question': None, 'reason': None}
        result = {'choices': [{'message': {'content': json.dumps({'supported': [True] * len(payload['claims'])} if checking else draft, ensure_ascii=False)},
                              'finish_reason': 'stop'}]}
        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', 9000), Handler).serve_forever()
