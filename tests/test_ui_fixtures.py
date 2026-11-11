"""Validate frontend data against Python contracts and original source text."""

from datetime import date
import json
from pathlib import Path
import unittest
import zipfile

from legal_contracts import (
    Answer, AnswerStatus, Claim, Document, DocumentKind, Evidence, Message,
    MessageRole, Passage, Query, SCHEMA_VERSION,
)
from scripts.build_ui_fixtures import build_fixtures, OUTPUT, ROOT


def document(raw):
    values = raw | {'kind': DocumentKind(raw['kind'])}
    for key in ('valid_from', 'valid_to', 'signed_at', 'snapshot_date'):
        values[key] = date.fromisoformat(raw[key]) if raw[key] else None
    return Document(**values)


def pair(case):
    q, a = case['query'], case['answer']
    query = Query(**(q | {
        'history': tuple(Message(MessageRole(m['role']), m['content']) for m in q['history']),
        'event_date': date.fromisoformat(q['event_date']) if q['event_date'] else None,
        'document_ids': tuple(q['document_ids']),
    }))
    answer = Answer(**(a | {
        'status': AnswerStatus(a['status']),
        'claims': tuple(Claim(c['text'], tuple(c['passage_ids'])) for c in a['claims']),
        'sources': tuple(Evidence(**s) for s in a['sources']),
        'missing_information': tuple(a['missing_information']),
    }))
    return query, answer


class UIFixtureTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(OUTPUT.read_text())
        self.documents = {d['document_id']: document(d) for d in self.data['documents']}
        self.passages = {p['passage_id']: Passage(**p) for p in self.data['passages']}

    def test_all_states_roundtrip_and_validate_against_shared_contract(self):
        self.assertTrue(self.data['mock'])
        self.assertEqual(self.data['schema_version'], SCHEMA_VERSION)
        self.assertEqual({c['answer']['status'] for c in self.data['cases']}, {s.value for s in AnswerStatus})
        ids = [c['query']['request_id'] for c in self.data['cases']]
        self.assertEqual(len(ids), len(set(ids)))
        for case in self.data['cases']:
            query, answer = pair(case)
            with self.subTest(name=case['name']):
                answer.validate_for(query, self.documents, self.passages)
                self.assertEqual(answer.to_dict(), case['answer'])
                self.assertEqual(query.to_dict(), case['query'])

    def test_lease_matches_full_corpus_and_two_independent_claims(self):
        case = next(c for c in self.data['cases'] if c['name'] == 'lease_answered')
        _, answer = pair(case)
        self.assertEqual(len(answer.claims), 2)
        self.assertEqual(len(answer.sources), 2)
        selected = self.passages[case['ui']['selected_passage_id']]
        self.assertEqual(selected.locator, 'п. 3.2')
        original = self.documents[selected.document_id]
        with zipfile.ZipFile(ROOT / 'docs/materials/knowledge-base.zip') as archive:
            self.assertEqual(original.text, archive.read(original.source_name).decode('utf-8-sig'))
        self.assertGreater(len(original.text), 2000)
        self.assertIsNone(original.version_label)
        self.assertIsNone(original.valid_from)
        self.assertEqual(original.signed_at, date(2024, 8, 1))

    def test_selected_source_belongs_to_answer_and_is_exact_substring(self):
        for case in self.data['cases']:
            selected = case['ui']['selected_passage_id']
            if selected is not None:
                self.assertIn(selected, [s['passage_id'] for s in case['answer']['sources']])
                passage = self.passages[selected]
                passage.validate_in(self.documents[passage.document_id])
            else:
                self.assertFalse(case['answer']['sources'])

    def test_next_action_distinguishes_retry_clarification_and_missing_evidence(self):
        cases = {c['name']: c for c in self.data['cases']}
        self.assertEqual(cases['technical_error']['ui']['next_action']['type'], 'retry')
        for name in ('clarification', 'insufficient_evidence', 'partial'):
            self.assertEqual(cases[name]['ui']['next_action']['type'], 'continue')
            self.assertTrue(cases[name]['answer']['missing_information'])
        error = cases['technical_error']
        self.assertTrue(error['ui']['preserve_question'])
        self.assertTrue(error['query']['question'])
        self.assertFalse(error['answer']['sources'])
        self.assertFalse(error['answer']['missing_information'])
        for case in cases.values():
            self.assertTrue(case['ui']['next_action']['label'])
            self.assertIn('не получен от модели', case['ui']['notice'])

    def test_client_waiting_states_are_separate_from_answer_status(self):
        for state in self.data['client_states']:
            self.assertIsNone(state['answer'])
            self.assertNotIn(state['name'], {s.value for s in AnswerStatus})
        loading = next(s for s in self.data['client_states'] if s['name'] == 'loading')
        self.assertTrue(loading['submit_disabled'])
        self.assertTrue(loading['cancel_available'])

    def test_regeneration_is_deterministic_and_excludes_runtime_inputs(self):
        self.assertEqual(self.data, build_fixtures())
        self.assertEqual(build_fixtures(), build_fixtures())
        self.assertNotIn('demo_output.csv', self.data['generated_from'])
        self.assertTrue(all(Path(p).parts[0] == 'tests' for p in self.data['generated_from']))
