"""HTTP-to-shared-engine acceptance with source identity and safe errors."""

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from legal_batch import process_queries
from legal_chunks import chunk_documents
from legal_contracts import AnswerStatus, Query
from legal_engine import RetrievalEngine
from legal_loader import load_corpus
from web.api.main import ApiService, MAX_REQUEST_BYTES, create_app

ROOT = Path(__file__).resolve().parents[1]


class RecordingClient:
    def __init__(self):
        self.calls = []
        self.closed = 0

    def complete(self, messages, *, deadline=None):
        payload = json.loads(messages[1]['content'])
        if 'claims' in payload:
            return SimpleNamespace(text=json.dumps({'supported': [True] * len(payload['claims'])}))
        self.calls.append(payload)
        selected = next((p for p in payload['context'] if '4.3' in (p['locator'] or '')),
                        payload['context'][0])
        return SimpleNamespace(text=json.dumps({
            'status': 'answered', 'claims': [{'text': 'Положение найдено в документе.',
                                            'passage_ids': [selected['passage_id']]}],
            'missing_information': [], 'clarification_question': None, 'reason': None,
        }))

    def close(self):
        self.closed += 1


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)

    def setUp(self):
        self.completer = RecordingClient()
        self.engine = RetrievalEngine(self.corpus.documents, self.passages, self.completer)
        self.service = ApiService(self.corpus.documents, self.passages, self.engine)
        self.http = self.enterContext(TestClient(create_app(self.service)))
        self.query = Query('001', 'беспрепятственный доступ транспорта')

    def test_api_and_batch_use_identical_logic_and_source_ids(self):
        response = self.http.post('/api/questions', json=self.query.to_dict())
        self.assertEqual(response.status_code, 200)
        result = response.json()
        batch = process_queries([self.query], self.engine)[0]
        self.assertEqual(result['answer_text'], batch['answer'])
        self.assertEqual(result['request_id'], '001')
        self.assertEqual(result['status'], 'answered')
        for source in result['sources']:
            passage = self.http.get('/api/passages/' + source['passage_id']).json()
            document = self.http.get('/api/documents/' + source['document_id']).json()
            self.assertEqual(passage['text'], document['text'][passage['start']:passage['end']])
            self.assertIn(source['quote'], passage['text'])

    def test_metadata_list_and_full_original_only_use_registry(self):
        response = self.http.get('/api/documents')
        self.assertEqual(len(response.json()), 21)
        self.assertTrue(all('text' not in d for d in response.json()))
        document = self.corpus.documents[0]
        original = self.http.get('/api/documents/' + document.document_id + '/original')
        self.assertEqual(original.text, document.text)
        self.assertIn('text/plain', original.headers['content-type'])
        self.assertEqual(self.http.get('/api/documents/' + document.document_id).json(), document.to_dict())
        self.assertFalse(self.completer.calls)

    def test_unknown_ids_and_encoded_paths_never_read_files(self):
        for path in ['/api/documents/unknown', '/api/passages/unknown',
                     '/api/documents/%2e%2e%2f.env', '/api/documents/etc/passwd',
                     '/api/passages/%2fetc%2fpasswd', '/api/documents/unknown/original']:
            with self.subTest(path=path):
                response = self.http.get(path)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(set(response.json()), {'detail'})
        self.assertFalse(self.completer.calls)

    def test_history_date_and_document_restrictions_are_preserved(self):
        document_id = next(d.document_id for d in self.corpus.documents if 'Северный Склад' in d.source_name)
        raw = self.query.to_dict() | {'event_date': '2024-08-01', 'document_ids': [document_id],
                                     'history': [{'role': 'user', 'content': 'Договор А-08/2024'}]}
        result = self.http.post('/api/questions', json=raw)
        self.assertEqual(result.status_code, 200)
        call = self.completer.calls[-1]
        self.assertEqual(call['query']['history'], raw['history'])
        self.assertEqual(call['query']['event_date'], '2024-08-01')
        self.assertTrue(all(p['document_id'] == document_id for p in call['context']))
        self.http.post('/api/questions', json=self.query.to_dict() | {'request_id': 'independent'})
        self.assertEqual(self.completer.calls[-1]['query']['history'], [])

    def test_bad_queries_fail_before_engine_without_echoing_content(self):
        private = 'PRIVATE_INPUT_NOT_FOR_ERROR_447'
        malformed = [self.query.to_dict() | {'unknown': private}, {'question': private},
                     self.query.to_dict() | {'request_id': 1}, self.query.to_dict() | {'question': ' '},
                     self.query.to_dict() | {'event_date': '20240801'},
                     self.query.to_dict() | {'history': [{'role': 'system', 'content': private}]},
                     self.query.to_dict() | {'history': [{'role': 'user', 'content': private, 'extra': 1}]},
                     self.query.to_dict() | {'document_ids': ['unknown']},
                     self.query.to_dict() | {'document_ids': [True]},
                     self.query.to_dict() | {'history': None}, []]
        for data in malformed:
            with self.subTest(data=data):
                response = self.http.post('/api/questions', json=data)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(private, response.text)
        for raw in ['{"request_id":"a","request_id":"b","question":"q"}',
                    '{"question":NaN}', 'bad json', '\xff']:
            response = self.http.post('/api/questions', content=raw,
                                      headers={'content-type': 'application/json'})
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.http.post('/api/questions', content='x').status_code, 415)
        self.assertEqual(self.http.post('/api/questions', content='x' * (MAX_REQUEST_BYTES + 1),
                                       headers={'content-type': 'application/json'}).status_code, 413)
        self.assertFalse(self.completer.calls)

    def test_broken_engine_or_fabricated_sources_never_escape_as_answered(self):
        marker = 'PRIVATE_PROVIDER_ERROR_662'
        self.service.engine = SimpleNamespace(answer=lambda q: (_ for _ in ()).throw(RuntimeError(marker)))
        response = self.http.post('/api/questions', json=self.query.to_dict())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['status'], 'technical_error')
        self.assertFalse(response.json()['sources'])
        self.assertNotIn(marker, response.text)
        valid = self.engine.answer(self.query)
        forged = replace(valid, sources=(replace(valid.sources[0], quote='Неподтверждённая цитата'),))
        self.service.engine = SimpleNamespace(answer=lambda q: forged)
        self.assertEqual(self.http.post('/api/questions', json=self.query.to_dict()).status_code, 503)

    def test_lifespan_builds_once_and_closes_shared_client(self):
        with patch.dict(os.environ, {'LLM_BASE_URL': 'http://fixture.invalid/v1', 'ANSWER_MODE': 'structured',
                                     'LLM_API_KEY': 'synthetic-test-value', 'LLM_MODEL': 'fixture'}, clear=True), \
                patch('web.api.main.ProxyClient', return_value=self.completer), \
                patch('web.api.main.load_corpus', wraps=load_corpus) as loader:
            with TestClient(create_app(data_dir=ROOT / 'docs/materials')) as http:
                for _ in range(2):
                    self.assertEqual(http.post('/api/questions', json=self.query.to_dict()).status_code, 200)
                self.assertEqual(loader.call_count, 1)
            self.assertEqual(self.completer.closed, 1)

    def test_default_web_answer_uses_prose_and_links_cited_clause(self):
        class ProseClient:
            closed = 0

            def complete(self, messages, *, deadline=None):
                return SimpleNamespace(text='Арендодатель обязан обеспечить беспрепятственный доступ '
                                            'транспорта (п. 4.3 договора аренды № А-08/2024).')

            def close(self):
                self.closed += 1

        with patch.dict(os.environ, {'LLM_BASE_URL': 'http://fixture.invalid/v1',
                                     'LLM_API_KEY': 'synthetic-test-value', 'LLM_MODEL': 'fixture'}, clear=True),                 patch('web.api.main.ProxyClient', return_value=ProseClient()):
            with TestClient(create_app(data_dir=ROOT / 'docs/materials')) as http:
                answer = http.post('/api/questions', json=self.query.to_dict()).json()
                self.assertEqual(answer['status'], 'answered')
                passage = http.get('/api/passages/' + answer['sources'][0]['passage_id']).json()
                document = http.get('/api/documents/' + passage['document_id']).json()
        self.assertTrue(passage['locator'].endswith('п. 4.3'))
        self.assertIn(answer['sources'][0]['quote'], passage['text'])
        self.assertEqual(document['title'], 'Договор аренды А-08/2024 Северный Склад')

    def test_unexpanded_env_names_do_not_abort_unconfigured_web(self):
        names = ('LLM_BASE_URL', 'OPENAI_BASE_URL', 'BASE_URL', 'LLM_API_KEY',
                 'OPENAI_API_KEY', 'LLM_MODEL', 'OPENAI_MODEL', 'GEN_MODEL')
        with patch.dict(os.environ, {name: name for name in names}, clear=True), \
                patch('web.api.main.ProxyClient') as client:
            with TestClient(create_app(data_dir=ROOT / 'docs/materials')) as web:
                self.assertFalse(web.get('/api/health').json()['answer_service_configured'])
            client.assert_not_called()

    def test_partial_real_configuration_still_fails_startup(self):
        with patch.dict(os.environ, {'LLM_MODEL': 'configured-but-no-access'}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'API startup failed'):
                with TestClient(create_app(data_dir=ROOT / 'docs/materials')):
                    pass

    def test_without_proxy_documents_are_available_and_questions_fail_explicitly(self):
        with patch.dict(os.environ, {}, clear=True):
            with TestClient(create_app(data_dir=ROOT / 'docs/materials')) as http:
                health = http.get('/api/health').json()
                self.assertEqual(health['documents'], 21)
                self.assertFalse(health['answer_service_configured'])
                response = http.post('/api/questions', json=self.query.to_dict())
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()['status'], AnswerStatus.TECHNICAL_ERROR)

    def test_frontend_and_api_share_origin_and_unknown_api_stays_json(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = root / 'dist'
            assets.mkdir()
            (assets / 'index.html').write_text('<h1>Chat application</h1>')
            (root / 'private.txt').write_text('SHOULD_NOT_BE_SERVED')
            with TestClient(create_app(self.service, static_dir=assets)) as http:
                self.assertIn('Chat application', http.get('/').text)
                self.assertEqual(http.get('/api/unknown').status_code, 404)
                self.assertEqual(http.get('/%2e%2e/private.txt').status_code, 404)
                self.assertEqual(http.get('/docs').status_code, 200)

    def test_loaded_temporal_metadata_is_available_in_document_api(self):
        with patch.dict(os.environ, {}, clear=True):
            with TestClient(create_app(data_dir=ROOT / 'docs/materials')) as http:
                documents = http.get('/api/documents').json()
                letter = next(d for d in documents if 'Письмо' in d['source_name'])
                self.assertEqual(letter['signed_at'], '2025-04-15')
                self.assertEqual(letter['valid_from'], '2025-04-21')
                self.assertNotIn('text', letter)
                endpoint = '/api/documents/' + letter['document_id']
                document = http.get(endpoint).json()
                self.assertEqual(document['applicability'], letter['applicability'])
                self.assertEqual(http.get(endpoint + '/original').text, document['text'])

    def test_startup_errors_do_not_expose_configuration_values(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as caught:
                with TestClient(create_app(data_dir=Path(directory))):
                    pass
            self.assertEqual(str(caught.exception), 'API startup failed: check corpus and proxy configuration.')
