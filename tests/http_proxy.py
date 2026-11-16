"""Offline HTTP completer for the Compose smoke; never part of the runtime image."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re

_WORD = re.compile(r'[а-яёa-z0-9]+')


def _stems(text):
    return {word[:5] for word in _WORD.findall(text.lower()) if len(word) > 3}


def prose_answer(content):
    question = content.rsplit('ВОПРОС\n', 1)[-1]
    blocks = re.findall(r'^=== (.+?) ===\n(.*?)(?=^=== |\Z)', content, re.M | re.S)
    article = re.search(r'(?:ст\.|стать\w*)\s*(\d+(?:\.\d+)?)', question)
    if article:
        for name, body in blocks:
            if f'Статья {article.group(1)}.' in name:
                lines = [line.strip() for line in body.splitlines() if len(line.split()) >= 5]
                line = max(lines, key=lambda item: len(_stems(item) & _stems(question)))
                code = 'НК РФ' if 'НК РФ' in name else 'ТК РФ' if 'ТК РФ' in name else name
                return f'{line} (ст. {article.group(1)} {code}).'
    number = re.search(r'[А-ЯA-Z]{1,2}-\d{2}/\d{4}', question)
    wanted = number.group().replace('/', '-') if number else None
    candidates = []
    for name, body in blocks:
        if wanted and wanted not in name:
            continue
        for line in body.splitlines():
            clause = re.match(r'(\d+\.\d+)\.\s', line.strip())
            if clause:
                candidates.append((len(_stems(line) & _stems(question)), name, clause.group(1), line.strip()))
    if not candidates:
        return 'В базе знаний нет документов по этому вопросу.'
    best = max(candidates, key=lambda item: item[0])
    return f'{best[3]} (п. {best[2]} — {best[1]}).'


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/v1/chat/completions':
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        try:
            payload = json.loads(request['messages'][1]['content'])
        except ValueError:
            self.reply(prose_answer(request['messages'][1]['content']))
            return
        checking = 'claims' in payload
        # Technical browser tests can cite the engine's preferred historical
        # edition without pretending this synthetic provider is a legal oracle.
        preferred = {item['document_id'] for item in payload.get('temporal_context', {}).get('preferred_company_editions', [])}
        candidates = [p for p in payload['context'] if p['document_id'] in preferred] or payload['context']
        passage = next((p for p in candidates if '4.3' in (p['locator'] or '')), candidates[0])
        draft = {'status': 'answered', 'claims': [{'text': passage['text'],
                 'passage_ids': [passage['passage_id']]}], 'missing_information': [],
                 'clarification_question': None, 'reason': None}
        self.reply(json.dumps({'supported': [True] * len(payload['claims'])} if checking else draft, ensure_ascii=False))

    def reply(self, content):
        result = {'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]}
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
