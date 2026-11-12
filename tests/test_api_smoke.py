"""Proxy preflight never confuses synthetic transport, missing access or failures with live success."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

from scripts.check_api import run_probe

ENV = {'BASE_URL': 'http://synthetic.invalid/v1', 'OPENAI_API_KEY': 'synthetic-smoke-key',
       'GEN_MODEL': 'fixture-generation', 'EMB_MODEL': 'fixture-embedding',
       'RERANKER_MODEL': 'fixture-reranker'}


class ApiSmokeTests(unittest.TestCase):
    def test_cli_preflight_from_another_directory_never_exposes_configuration(self):
        script = Path(__file__).resolve().parents[1] / 'scripts/check_api.py'
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(script)], cwd=directory,
                                    env=ENV, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'ready_not_run')
        self.assertFalse(report['live_request_attempted'])
        for value in ENV.values():
            self.assertNotIn(value, result.stdout + result.stderr)

    def test_missing_configuration_and_preflight_make_no_client(self):
        with patch('legal_client.ProxyClient') as client:
            report = run_probe({}, live=True)
            self.assertEqual(report['status'], 'blocked_missing_configuration')
            self.assertFalse(report['live_model_called'])
            self.assertEqual(run_probe(ENV)['status'], 'ready_not_run')
            self.assertEqual(run_probe(ENV | {'BASE_URL': 'bad'}, live=True)['status'],
                             'blocked_invalid_configuration')
            client.assert_not_called()

    def test_all_routes_use_same_proxy_and_key_but_mock_is_never_live(self):
        paths = []
        def respond(request):
            paths.append(request.url.path)
            self.assertEqual(request.headers['Authorization'], 'Bearer ' + ENV['OPENAI_API_KEY'])
            body = json.loads(request.content)
            if request.url.path.endswith('/chat/completions'):
                self.assertEqual(body['model'], ENV['GEN_MODEL'])
                return httpx.Response(200, json={'choices': [{'message': {'content': 'Готово'}, 'finish_reason': 'stop'}]})
            if request.url.path.endswith('/embeddings'):
                self.assertEqual(body['model'], ENV['EMB_MODEL'])
                return httpx.Response(200, json={'data': [{'index': 1, 'embedding': [0, 1]}, {'index': 0, 'embedding': [1, 0]}]})
            self.assertEqual(body['model'], ENV['RERANKER_MODEL'])
            return httpx.Response(200, json={'results': [{'index': 0, 'relevance_score': 0.9}]})
        report = run_probe(ENV, live=True, transport=httpx.MockTransport(respond))
        self.assertEqual(paths, ['/v1/chat/completions', '/v1/embeddings', '/v1/rerank'])
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['mode'], 'contract_test')
        self.assertFalse(report['live_model_called'])
        self.assertTrue(all(v['contract_verified'] and not v['live_verified'] for v in report['endpoints'].values()))
        text = json.dumps(report)
        for value in ENV.values():
            self.assertNotIn(value, text)

    def test_access_denied_stops_without_retries_and_does_not_expose_response(self):
        for code in (401, 403):
            calls = []
            def denied(request):
                calls.append(request)
                return httpx.Response(code, text=ENV['OPENAI_API_KEY'])
            report = run_probe(ENV, live=True, transport=httpx.MockTransport(denied))
            self.assertEqual(len(calls), 1)
            self.assertEqual(report['status'], 'failed')
            self.assertTrue(all(v['status'] == 'blocked_access_denied' for v in report['endpoints'].values()))
            self.assertNotIn(ENV['OPENAI_API_KEY'], json.dumps(report))

    def test_missing_optional_ids_are_not_guessed(self):
        def respond(request):
            self.assertTrue(request.url.path.endswith('/chat/completions'))
            return httpx.Response(200, json={'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}]})
        env = {k: v for k, v in ENV.items() if k not in {'EMB_MODEL', 'RERANKER_MODEL'}}
        report = run_probe(env, live=True, transport=httpx.MockTransport(respond))
        self.assertEqual(report['status'], 'partial_optional_unconfirmed')
        self.assertFalse(report['endpoints']['rerank']['request_attempted'])

    def test_bad_json_timeout_and_rate_limit_are_not_passes_or_raw_diagnostics(self):
        for fault in ('json', 'timeout', '429'):
            def respond(request):
                if fault == 'timeout':
                    raise httpx.ReadTimeout(ENV['OPENAI_API_KEY'], request=request)
                return httpx.Response(429 if fault == '429' else 200, text=ENV['OPENAI_API_KEY'])
            report = run_probe(ENV, live=True, transport=httpx.MockTransport(respond))
            self.assertEqual(report['status'], 'failed')
            self.assertFalse(report['endpoints']['generation']['contract_verified'])
            self.assertNotIn(ENV['OPENAI_API_KEY'], json.dumps(report))


if __name__ == '__main__':
    unittest.main()
