"""Loopback-only D2-D3 stack: real engine/corpus, explicitly synthetic HTTP model.

Never import this module from production. Test controls exist only in this server.
"""

import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread

import uvicorn
from fastapi.staticfiles import StaticFiles

from legal_chunks import chunk_documents
from legal_client import ProxyClient
from legal_config import Settings
from legal_loader import load_corpus
from tests.http_proxy import Handler
from web.api.main import ApiService, answer_engine, create_app, web_documents

ROOT = Path(__file__).resolve().parents[1]


def main():
    state = {'calls': 0, 'failures': 0}
    lock = Lock()

    class SyntheticHandler(Handler):
        def do_POST(self):
            with lock:
                state['calls'] += 1
                fail = state['failures'] > 0
                state['failures'] = max(0, state['failures'] - 1)
            if fail:
                self.rfile.read(int(self.headers['Content-Length']))
                body = json.dumps({'choices': [{'message': {'content': ''},
                                               'finish_reason': 'stop'}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                super().do_POST()

    proxy = ThreadingHTTPServer(('127.0.0.1', 0), SyntheticHandler)
    Thread(target=proxy.serve_forever, daemon=True).start()
    settings = Settings.from_env({
        'LLM_BASE_URL': f'http://127.0.0.1:{proxy.server_port}/v1',
        'LLM_API_KEY': 'synthetic-web-demo-only',
        'LLM_MODEL': 'synthetic-web-demo-only',
    })
    client = ProxyClient(settings)
    corpus = load_corpus(ROOT / 'docs/materials')
    passages = chunk_documents(corpus.documents)
    engine = answer_engine(corpus.documents, passages, client, settings)
    app = create_app(ApiService(web_documents(corpus.documents), passages, engine),
                     static_dir=ROOT / 'artifacts/nonexistent-web-demo-static')

    @app.get('/_test/provider')
    def provider():
        with lock:
            return {'synthetic': True, 'calls': state['calls']}

    @app.post('/_test/fail-next')
    def fail_next():
        with lock:
            state['failures'] = 2
        return {'synthetic': True}

    app.mount('/', StaticFiles(directory=ROOT / 'frontend/dist', html=True))
    try:
        uvicorn.run(app, host='127.0.0.1', port=5190, access_log=False)
    finally:
        client.close()
        proxy.shutdown()
        proxy.server_close()


if __name__ == '__main__':
    main()
