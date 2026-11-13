"""Adversarial draft and evidence checks through the public validation gate."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_contracts import (
    AnswerStatus, Claim, Document, DocumentKind, Evidence, Passage, Query,
)
from legal_engine import answer as engine_answer
from legal_render import render_answer
from legal_validate import MAX_DRAFT_CHARS, ValidationError, validate_answer, validate_draft

ROOT = Path(__file__).resolve().parents[1]


class ValidationTests(unittest.TestCase):
    def setUp(self):
        data = json.loads((ROOT / 'tests/fixtures/answers.json').read_text())
        self.documents = {d['document_id']: Document(**(d | {'kind': DocumentKind(d['kind'])}))
                          for d in data['documents']}
        self.passages = {p['passage_id']: Passage(**p) for p in data['passages']}
        self.query = Query('validation-001', 'Когда платить по учебному договору С-01?')
        self.drafts = {c['name']: {k: v for k, v in c['answer'].items() if k in {
            'status', 'claims', 'missing_information', 'clarification_question', 'reason',
        }} for c in data['cases']}
        self.draft = deepcopy(self.drafts['answered'])
        self.pid = self.draft['claims'][0]['passage_ids'][0]

    def validate(self, draft=None, **kwargs):
        return validate_draft(json.dumps(self.draft if draft is None else draft, ensure_ascii=False),
                              self.query, kwargs.get('documents', self.documents),
                              kwargs.get('passages', self.passages))

    def test_all_model_statuses_pass_with_server_owned_evidence(self):
        for status, draft in self.drafts.items():
            if status == 'technical_error':
                continue
            with self.subTest(status=status):
                answer = self.validate(draft)
                self.assertEqual(answer.status.value, status)
                self.assertEqual(answer.request_id, self.query.request_id)
                validate_answer(answer, self.query, self.documents, self.passages)
                for source in answer.sources:
                    self.assertEqual(source.quote, self.passages[source.passage_id].text)
                self.assertTrue(render_answer(answer, self.documents, self.passages))

    def test_fabricated_file_locator_quote_or_free_text_cannot_enter_schema(self):
        # Extra model fields are ignored, never rejected wholesale and never
        # copied: files, locators, quotes, IDs and text stay server-owned.
        expected = self.validate()
        for field, value in (('source_name', 'invented.txt'), ('locator', 'п. 999'),
                             ('quote', 'Оплата через 90 дней.'), ('answer_text', 'непроверенный текст'),
                             ('sources', [{'document_id': 'invented', 'quote': '90 дней'}]),
                             ('documents', []), ('request_id', 'foreign')):
            with self.subTest(field=field):
                answer = self.validate(self.draft | {field: value})
                self.assertEqual(answer, expected)
        for field in ('source_name', 'locator', 'quote', 'document_id'):
            draft = deepcopy(self.draft)
            draft['claims'][0][field] = 'fabricated'
            with self.subTest(claim_field=field):
                answer = self.validate(draft)
                self.assertEqual(answer, expected)
                self.assertNotIn('fabricated', answer.to_json())

    def test_unknown_and_excluded_passage_ids_are_blocked(self):
        for pid in ('invented.txt#п.999', next(p for p in self.passages if p != self.pid)):
            draft = deepcopy(self.draft)
            draft['claims'][0]['passage_ids'] = [pid]
            with self.subTest(pid=pid):
                answer = self.validate(draft, passages={self.pid: self.passages[self.pid]})
                self.assertEqual(answer.status, AnswerStatus.INSUFFICIENT_EVIDENCE)
                self.assertFalse(answer.claims)
                self.assertFalse(answer.sources)
                self.assertNotIn(pid, answer.to_json())

    def test_answer_quote_must_exist_verbatim_in_original_passage(self):
        answer = self.validate()
        original = answer.sources[0]
        for quote in ('Оплата через 90 календарных дней.', original.quote.replace('10', '100'),
                      original.quote.upper()):
            forged = replace(answer, sources=(replace(original, quote=quote),))
            with self.subTest(quote=quote), self.assertRaises(ValidationError):
                validate_answer(forged, self.query, self.documents, self.passages)
        exact_excerpt = replace(original, quote='10 календарных дней')
        validate_answer(replace(answer, sources=(exact_excerpt,)), self.query,
                        self.documents, self.passages)

    def test_foreign_request_file_and_fabricated_point_are_rejected(self):
        answer = self.validate()
        with self.assertRaises(ValidationError):
            validate_answer(answer, replace(self.query, request_id='another'), self.documents, self.passages)
        with self.assertRaises(ValidationError):
            validate_answer(replace(answer, sources=(replace(answer.sources[0], document_id='fake-file'),)),
                            self.query, self.documents, self.passages)
        forged = replace(answer, claims=(Claim('Неверный пункт', ('fake-p999',)),),
                         sources=(Evidence('fake-p999', answer.sources[0].document_id, '10 дней'),))
        with self.assertRaises(ValidationError):
            validate_answer(forged, self.query, self.documents, self.passages)

    def test_registry_tampering_and_wrong_offsets_are_rejected(self):
        p = self.passages[self.pid]
        for passages in ({'fake-key': p}, {p.passage_id: 'not a Passage'},
                         {p.passage_id: replace(p, start=p.start + 1, end=p.end + 1)},
                         {p.passage_id: replace(p, text='я' * len(p.text))}):
            with self.subTest(passages=passages), self.assertRaises(ValidationError):
                self.validate(passages=passages)
        d = self.documents[p.document_id]
        with self.assertRaises(ValidationError):
            self.validate(documents={d.document_id: replace(d, document_id='fake-file')})

    def test_fenced_or_wrapped_json_is_accepted_without_the_wrapper(self):
        valid = json.dumps(self.draft)
        expected = self.validate()
        for text in (valid + '\nнепроверенный ответ', '```json\n' + valid + '\n```',
                     'Вот ответ:\n' + valid, '```\n' + valid + '\n```'):
            with self.subTest(text=text[:20]):
                answer = validate_draft(text, self.query, self.documents, self.passages)
                self.assertEqual(answer, expected)
                self.assertNotIn('непроверенный ответ', answer.to_json())

    def test_json_duplicates_and_constants_are_rejected(self):
        valid = json.dumps(self.draft)
        invalid = [valid.replace('"status":', '"status":"partial","status":', 1),
                   valid.replace('"text":', '"text":"подмена","text":', 1),
                   valid.replace('null', 'NaN', 1), valid.replace('null', 'Infinity', 1),
                   '[]', 'null', '{}', '"строка"', ' ' * (MAX_DRAFT_CHARS + 1),
                   '[' * 2000 + ']' * 2000, None, b'{}']
        for text in invalid:
            with self.subTest(text_type=type(text)), self.assertRaises(ValidationError):
                validate_draft(text, self.query, self.documents, self.passages)

    def test_missing_status_bad_types_and_forbidden_status_fail(self):
        cases = [self.draft | {'status': 'technical_error'}, self.draft | {'status': 'new_status'},
                 self.draft | {'claims': {}}, {k: v for k, v in self.draft.items() if k != 'status'}]
        for draft in cases:
            with self.subTest(draft=draft), self.assertRaises(ValidationError):
                self.validate(draft)

    def test_recoverable_shape_slips_are_normalized(self):
        expected = self.validate()
        same = [self.draft | {'missing_information': 'not a list'},
                self.draft | {'claims': [{'text': self.draft['claims'][0]['text'], 'passage_ids': self.pid}]},
                self.draft | {'claims': [{'text': self.draft['claims'][0]['text'], 'passage_ids': [self.pid, self.pid]}]},
                self.draft | {'clarification_question': '', 'reason': ''}]
        same += [{k: v for k, v in self.draft.items() if k != field}
                 for field in ('missing_information', 'clarification_question', 'reason')]
        for draft in same:
            with self.subTest(draft=draft):
                self.assertEqual(self.validate(draft).claims, expected.claims)
        for draft in (self.draft | {'claims': []}, {k: v for k, v in self.draft.items() if k != 'claims'},
                      self.draft | {'claims': [{'text': '', 'passage_ids': [self.pid]}]}):
            with self.subTest(empty=draft):
                answer = self.validate(draft)
                self.assertEqual(answer.status, AnswerStatus.INSUFFICIENT_EVIDENCE)
                self.assertFalse(answer.claims)

    def test_unverified_draft_never_reaches_ready_answer_or_leaks_raw_text(self):
        marker = 'RAW_UNVERIFIED_PROVIDER_CONTENT_917'
        draft = self.draft | {'answer_text': marker}
        class Client:
            def complete(self, messages, *, deadline=None):
                return SimpleNamespace(text=json.dumps(draft))
        result = engine_answer(self.query, client=Client(), documents=self.documents,
                               passages=tuple(self.passages.values()))
        self.assertEqual(result.status, AnswerStatus.TECHNICAL_ERROR)
        self.assertFalse(result.claims)
        self.assertFalse(result.sources)
        self.assertNotIn(marker, result.to_json())
        # The decoder ignores the model's own answer_text entirely.
        self.assertNotIn(marker, self.validate(draft).to_json())

    def test_evidence_deduplication_and_no_mutation(self):
        self.draft['claims'].append(deepcopy(self.draft['claims'][0]))
        before = deepcopy(self.draft)
        answer = self.validate()
        self.assertEqual(len(answer.claims), 2)
        self.assertEqual(len(answer.sources), 1)
        self.assertEqual(self.draft, before)
