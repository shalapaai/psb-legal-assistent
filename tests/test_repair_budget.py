import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_chunks import chunk_documents
from legal_contracts import AnswerStatus, Query
from legal_critic import REPAIR_RESERVE_SECONDS, repair_after_review
from legal_engine import review_and_repair
from legal_generation import generate_answer
from legal_loader import load_corpus

ROOT = Path(__file__).resolve().parents[1]
QUESTION = 'На какой срок можно выдать оригинал договора?'


def draft(text, pid):
    return json.dumps(dict(status='answered', claims=[dict(text=text, passage_ids=[pid])],
                           missing_information=[], clarification_question=None, reason=None),
                      ensure_ascii=False)


def verdict(ok, pid=None, code='lost_condition'):
    issues = [] if ok else [dict(claim_number=1, code=code, passage_ids=[pid])]
    return json.dumps(dict(supported=[ok], issues=issues))


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, messages, *, deadline=None):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(text=reply)


class RepairBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        corpus = load_corpus(ROOT / 'docs/materials')
        cls.documents = {d.document_id: d for d in corpus.documents}
        passages = chunk_documents(corpus.documents)
        cls.passage = next(p for p in passages if 'не более 3 (трёх) рабочих дней' in p.text
                           and 'Выдача оригиналов' in p.text)
        cls.pid = cls.passage.passage_id
        cls.query = Query('1', QUESTION)
        cls.baseline = generate_answer(cls.query, cls.documents, (cls.passage,), Scripted(
            draft('Оригинал выдаётся по заявке в СЭД.', cls.pid), json.dumps({'supported': [True]})))
        assert cls.baseline.status is AnswerStatus.ANSWERED

    def run_repair(self, client, **options):
        return repair_after_review(self.query, self.baseline, self.documents, (self.passage,), client, **options)

    def test_passed_review_needs_no_repair(self):
        client = Scripted(verdict(True))
        outcome = self.run_repair(client)
        self.assertEqual((outcome.status, outcome.answer, outcome.model_calls), ('not_needed', self.baseline, 1))

    def test_broken_or_unavailable_critic_never_marks_success_or_repairs(self):
        for reply in ('не JSON', '{"supported": [true]}', RuntimeError('provider down')):
            client = Scripted(reply)
            outcome = self.run_repair(client)
            self.assertEqual(outcome.status, 'skipped_unavailable_review')
            self.assertFalse(outcome.before.passed)
            self.assertIs(outcome.answer, self.baseline)
            self.assertEqual(len(client.calls), 1)

    def test_repair_gets_the_concrete_issue_and_evidence_and_is_rechecked(self):
        fixed = 'Оригинал выдаётся по заявке в СЭД на срок не более 3 (трёх) рабочих дней.'
        client = Scripted(verdict(False, self.pid), draft(fixed, self.pid), verdict(True))
        outcome = self.run_repair(client)
        self.assertEqual(outcome.status, 'repaired')
        self.assertEqual(outcome.answer.claims[0].text, fixed)
        self.assertTrue(outcome.after.passed)
        payload = json.loads(client.calls[1][1]['content'])
        self.assertEqual(payload['critic_issues'], [{'claim_number': 1, 'code': 'lost_condition',
                                                     'passage_ids': [self.pid]}])
        self.assertEqual(payload['critic_evidence'], {self.pid: self.passage.text})
        self.assertEqual(outcome.model_calls, 3)

    def test_repair_that_fails_the_second_review_keeps_the_baseline(self):
        client = Scripted(verdict(False, self.pid), draft('Оригинал выдаётся по заявке.', self.pid),
                          verdict(False, self.pid))
        outcome = self.run_repair(client)
        self.assertEqual(outcome.status, 'kept_baseline')
        self.assertIs(outcome.answer, self.baseline)

    def test_broken_second_review_is_not_an_approval(self):
        client = Scripted(verdict(False, self.pid), draft('Оригинал выдаётся по заявке в СЭД.', self.pid), 'oops')
        outcome = self.run_repair(client)
        self.assertEqual(outcome.status, 'kept_baseline')
        self.assertFalse(outcome.after.passed)

    def test_new_text_cannot_bypass_server_checks_even_if_critic_agrees(self):
        invented = 'Оригинал выдаётся на срок не более 5 (пяти) рабочих дней.'
        client = Scripted(verdict(False, self.pid), draft(invented, self.pid), verdict(True))
        outcome = self.run_repair(client)
        self.assertNotEqual(outcome.status, 'repaired')
        self.assertIs(outcome.answer, self.baseline)

    def test_invalid_repair_draft_keeps_the_baseline(self):
        client = Scripted(verdict(False, self.pid), 'not json')
        outcome = self.run_repair(client)
        self.assertEqual(outcome.status, 'repair_failed')
        self.assertIs(outcome.answer, self.baseline)
        self.assertEqual(len(client.calls), 2)

    def test_no_repair_without_time_budget(self):
        client = Scripted(verdict(False, self.pid))
        outcome = self.run_repair(client, deadline=100.0, clock=lambda: 100.0 - REPAIR_RESERVE_SECONDS + 1)
        self.assertEqual(outcome.status, 'skipped_budget')
        self.assertEqual(len(client.calls), 1)

    def test_at_most_one_repair_and_three_calls(self):
        replies = [verdict(False, self.pid), draft('Оригинал по заявке.', self.pid)] + [verdict(False, self.pid)] * 5
        client = Scripted(*replies)
        outcome = self.run_repair(client)
        self.assertLessEqual(len(client.calls), 3)
        self.assertEqual(outcome.model_calls, len(client.calls))

    def test_engine_entry_point_is_explicit(self):
        outcome = review_and_repair(self.query, self.baseline, client=Scripted(verdict(True)),
                                    documents=self.documents, passages=(self.passage,))
        self.assertEqual(outcome.status, 'not_needed')


if __name__ == '__main__':
    unittest.main()
