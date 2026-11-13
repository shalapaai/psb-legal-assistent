"""Reproduce and prevent the seven issues from review-9bf1b0e."""

import csv
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from legal_batch import run_batch
from legal_chunks import chunk_documents
from legal_contracts import Query
from legal_engine import RetrievalEngine
from legal_generation import generate_answer
from legal_loader import load_corpus

ROOT = Path(__file__).resolve().parents[1]


def stalled_worker(*args):
    # Ignores deadlines entirely: only supervisor termination can stop it.
    time.sleep(60)


def one_result_then_stall(queries, data_dir, deadline, connection):
    connection.send(('row', 0, {'id': queries[0].request_id, 'answer': 'Готовый ответ'}))
    time.sleep(60)


class ReviewRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.documents = {d.document_id: d for d in cls.corpus.documents}
        cls.passages = chunk_documents(cls.corpus.documents)

    def test_hard_budget_keeps_all_ids_even_if_worker_ignores_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'questions.csv').write_text('id,question\n001,Первый\n002,Второй\n')
            output = root / 'submission.csv'
            start = time.monotonic()
            with patch('legal_batch._batch_worker', stalled_worker):
                self.assertEqual(run_batch(root, output, timeout_seconds=0.3), 2)
            self.assertLess(time.monotonic() - start, 2.5)
            with output.open(newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([r['id'] for r in rows], ['001', '002'])
            self.assertTrue(all('бюджета времени' in r['answer'] for r in rows))

    def test_checkpoint_preserves_ready_answer_when_next_request_stalls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'questions.csv').write_text('id,question\n001,Первый\n002,Второй\n')
            output = root / 'submission.csv'
            with patch('legal_batch._batch_worker', one_result_then_stall):
                run_batch(root, output, timeout_seconds=1.0)
            with output.open(newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0], {'id': '001', 'answer': 'Готовый ответ'})
            self.assertEqual(rows[1]['id'], '002')
            self.assertIn('бюджета времени', rows[1]['answer'])

    def context(self, question):
        calls = []
        def complete(messages, *, deadline=None):
            calls.append(json.loads(messages[1]['content']))
            return SimpleNamespace(text=json.dumps({
                'status': 'insufficient_evidence', 'claims': [],
                'missing_information': ['Тестовая граница'],
                'clarification_question': None, 'reason': None,
            }))
        engine = RetrievalEngine(self.corpus.documents, self.passages,
                                 SimpleNamespace(complete=complete))
        engine.answer(Query('probe', question))
        return calls[0]['context']

    def test_demo_five_includes_both_regulations_and_effective_date(self):
        context = self.context('Договор на 12 млн рублей заключали в августе 2024 года. '
                               'Нужно ли было одобрение генерального директора?')
        text = '\n'.join(p['text'] for p in context)
        self.assertIn('свыше 10 000 000', text)
        self.assertIn('свыше 15 000 000', text)
        self.assertIn('Действует с 01.03.2025', text)
        self.assertIn('РЕДАКЦИЯ УТРАТИЛА СИЛУ с 01.03.2025', text)

    def test_delivery_includes_original_clause_and_amendment_scope(self):
        text = '\n'.join(p['text'] for p in self.context(
            'По П-17/2024 спецификация подписана 30.09.2024. Куда поставщик должен доставить партию?'))
        self.assertIn('г. Москва, ул. Складская, д. 4, стр. 2.', text)
        self.assertIn('после 1 октября 2024 г.', text)

    def test_foreign_template_keeps_special_checks(self):
        text = '\n'.join(p['text'] for p in self.context(
            '22 апреля 2025 используем типовую форму без изменений, но контрагент иностранный. '
            'Можно подписать без заключения комплаенс?'))
        self.assertIn('5.4.', text)
        self.assertIn('С 21 апреля 2025 г.', text)
        self.assertIn('без заключения службы комплаенс к подписанию не допускаются', text)

    def test_nine_hundred_days_are_rejected_before_model_verification(self):
        passage = next(p for p in self.passages if '30 (тридцати) календарных дней' in p.text)
        calls = []
        def complete(messages, *, deadline=None):
            calls.append(messages)
            return SimpleNamespace(text=json.dumps({
                'status': 'answered', 'claims': [{'text': 'Оплата через 900 календарных дней.',
                                                'passage_ids': [passage.passage_id]}],
                'missing_information': [], 'clarification_question': None, 'reason': None,
            }))
        answer = generate_answer(Query('1', 'Когда платить?'), self.documents,
                                 (passage,), SimpleNamespace(complete=complete))
        self.assertEqual(answer.status.value, 'insufficient_evidence')
        self.assertNotIn('900', answer.answer_text)
        self.assertFalse(answer.sources)
        self.assertEqual(len(calls), 1)

    def test_semantic_checker_disagreement_or_bad_json_blocks_publication(self):
        passage = next(p for p in self.passages if '30 (тридцати) календарных дней' in p.text)
        for check in [{'supported': [False]}, {'supported': []}, {'supported': ['true']},
                      {'status': 'answered'}]:
            calls = []
            def complete(messages, *, deadline=None):
                calls.append(deadline)
                draft = {'status': 'answered', 'claims': [{'text': 'Оплата за 30 календарных дней.',
                                                         'passage_ids': [passage.passage_id]}],
                         'missing_information': [], 'clarification_question': None, 'reason': None}
                return SimpleNamespace(text=json.dumps(draft if len(calls) == 1 else check))
            answer = generate_answer(Query('1', 'Срок?'), self.documents, (passage,),
                                     SimpleNamespace(complete=complete), deadline=12345)
            # An explicit rejection withholds the claim; an unreadable check
            # cannot approve anything and stays a technical error.
            rejected = check == {'supported': [False]}
            self.assertEqual(answer.status.value, 'insufficient_evidence' if rejected else 'technical_error')
            self.assertFalse(answer.claims)
            self.assertNotIn('30 календарных', answer.answer_text)
            self.assertEqual(calls, [12345] * (3 if rejected else 2))

    def test_empty_context_still_classifies_out_of_scope_request(self):
        calls = []
        def complete(messages, *, deadline=None):
            calls.append(messages)
            return SimpleNamespace(text=json.dumps({
                'status': 'out_of_scope', 'claims': [], 'missing_information': [],
                'clarification_question': None, 'reason': 'Я отвечаю на юридические вопросы.',
            }))
        result = generate_answer(Query('1', 'Рецепт чизкейка'), self.documents, (),
                                 SimpleNamespace(complete=complete))
        self.assertEqual(result.status.value, 'out_of_scope')
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(calls[0][1]['content'])['context'], [])

    def test_surrogate_input_is_rejected_before_engine(self):
        from fastapi.testclient import TestClient
        from web.api.main import ApiService, create_app

        engine = SimpleNamespace(answer=lambda q: self.fail('Engine must not see bad Unicode'))
        with TestClient(create_app(ApiService(self.corpus.documents, self.passages, engine))) as http:
            response = http.post('/api/questions', content='{"request_id":"\\ud800","question":"test"}',
                                 headers={'content-type': 'application/json'})
        self.assertEqual(response.status_code, 422)
