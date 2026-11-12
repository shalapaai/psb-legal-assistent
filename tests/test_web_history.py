"""D3-D1: explicit web dialogue through the real retrieval/validation boundary.

The corpus and API are real; the completer is synthetic and proves no LLM quality.
"""

import json
from types import SimpleNamespace
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from legal_chunks import chunk_documents
from legal_contracts import Message, MessageRole, Query
from legal_engine import RetrievalEngine
from legal_loader import load_corpus
from web.api.main import ApiService, create_app

ROOT = Path(__file__).resolve().parents[1]


class DialogueClient:
    def __init__(self):
        self.requests = []
        self.partial = False
        self.fail_next = False

    def complete(self, messages, **kwargs):
        payload = json.loads(messages[1]['content'])
        if 'claims' in payload:
            return SimpleNamespace(text=json.dumps({'supported': [True] * len(payload['claims'])}))
        self.requests.append(payload)
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError('PRIVATE_SYNTHETIC_PROVIDER_ERROR')
        passage = next(p for p in payload['context'] if '4.2' in (p['locator'] or ''))
        return SimpleNamespace(text=json.dumps({
            'status': 'partial' if self.partial else 'answered',
            'claims': [{'text': passage['text'], 'passage_ids': [passage['passage_id']]}],
            'missing_information': ['Уточните обстоятельства события.'] if self.partial else [],
            'clarification_question': 'На какую дату проверяем условия?' if self.partial else None,
            'reason': None,
        }, ensure_ascii=False))


class WebHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)

    def setUp(self):
        self.client = DialogueClient()
        engine = RetrievalEngine(self.corpus.documents, self.passages, self.client)
        service = ApiService(self.corpus.documents, self.passages, engine)
        self.http = self.enterContext(TestClient(create_app(service)))

    def ask(self, query):
        return self.http.post('/api/questions', json=query.to_dict())

    def clarified_query(self):
        first = Query('first', 'Какой срок оплаты по договору с Альфой?')
        response = self.ask(first)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer['status'], 'clarification')
        self.assertEqual(answer['sources'], [])
        self.assertEqual(self.client.requests, [])
        return Query('selected', 'П-17/2024', history=(
            Message(MessageRole.USER, first.question),
            Message(MessageRole.ASSISTANT, answer['answer_text']),
        ))

    def test_bare_contract_clarification_keeps_question_and_selects_only_that_contract(self):
        query = self.clarified_query()
        response = self.ask(query)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer['status'], 'answered')
        self.assertEqual(self.client.requests[-1]['query'], query.to_dict())
        names = {p['document']['source_name'] for p in self.client.requests[-1]['context']}
        self.assertTrue(names)
        self.assertTrue(all('П-17-2024' in name for name in names))
        for source in answer['sources']:
            document = self.http.get('/api/documents/' + source['document_id']).json()
            self.assertIn('П-17/2024', document['title'])
            self.assertIn(source['quote'], document['text'])

    def test_partial_answer_keeps_grounded_claims_and_accepts_the_next_explicit_turn(self):
        query = self.clarified_query()
        self.client.partial = True
        response = self.ask(query)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer['status'], 'partial')
        self.assertTrue(answer['claims'])
        self.assertTrue(answer['sources'])
        self.assertTrue(answer['missing_information'])
        self.assertTrue(answer['clarification_question'])
        next_query = Query('continued', 'На 2 октября 2024 года.', history=(
            *query.history,
            Message(MessageRole.USER, query.question),
            Message(MessageRole.ASSISTANT, answer['answer_text']),
        ))
        self.client.partial = False
        self.assertEqual(self.ask(next_query).json()['status'], 'answered')
        self.assertEqual(self.client.requests[-1]['query'], next_query.to_dict())

    def test_generation_failure_does_not_change_the_explicit_history_on_retry(self):
        query = self.clarified_query()
        self.client.fail_next = True
        failed = self.ask(query)
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json()['status'], 'technical_error')
        self.assertNotIn('PRIVATE_SYNTHETIC_PROVIDER_ERROR', failed.text)
        before = self.client.requests[-1]['query']
        retried = self.ask(query)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()['status'], 'answered')
        self.assertEqual(self.client.requests[-1]['query'], before)
        self.assertEqual(before, query.to_dict())

    def test_new_dialogue_with_reused_id_does_not_inherit_the_previous_contract(self):
        query = self.clarified_query()
        self.assertEqual(self.ask(query).json()['status'], 'answered')
        calls = len(self.client.requests)
        fresh = Query(query.request_id, 'Какой срок оплаты по договору с Альфой?')
        answer = self.ask(fresh).json()
        self.assertEqual(answer['status'], 'clarification')
        self.assertIn('П-17/2024', answer['clarification_question'])
        self.assertIn('ПТ-05/2023', answer['clarification_question'])
        self.assertEqual(answer['sources'], [])
        self.assertEqual(len(self.client.requests), calls)


if __name__ == '__main__':
    unittest.main()
