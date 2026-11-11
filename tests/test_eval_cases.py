"""Check curated labels against the immutable provided corpus, without an LLM."""

import csv
import hashlib
import json
from pathlib import Path
import unittest

from legal_contracts import AnswerStatus
from legal_loader import load_corpus

ROOT = Path(__file__).resolve().parents[1]


class EvaluationCasesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = [json.loads(line) for line in
                     (ROOT / 'eval/cases.jsonl').read_text().splitlines()]
        corpus = load_corpus(ROOT / 'docs/materials')
        cls.documents = {d.document_id: d for d in corpus.documents}
        cls.hashes = {e.file: e.sha256 for e in corpus.inventory}

    def test_splits_and_questions_are_independent_and_cover_required_behaviors(self):
        demo = [c for c in self.cases if c['split'] == 'demo']
        development = [c for c in self.cases if c['split'] == 'development']
        self.assertEqual(len(demo), 18)
        self.assertGreaterEqual(len(development), 30)
        self.assertEqual(len(demo) + len(development), len(self.cases))
        self.assertEqual(len({c['case_id'] for c in self.cases}), len(self.cases))
        self.assertEqual(len({c['question'].strip() for c in self.cases}), len(self.cases))
        tags = {tag for c in development for tag in c['tags']}
        self.assertTrue({'contracts', 'dates', 'conditions', 'missing', 'injection',
                         'history', 'illegal', 'out_of_scope', 'law'} <= tags)
        self.assertEqual({s for c in development for s in c['expected']['allowed_statuses']},
                         {s.value for s in AnswerStatus} - {'technical_error'})

    def test_every_reference_matches_original_bytes_and_character_offsets(self):
        archive_hash = hashlib.sha256(
            (ROOT / 'docs/materials/knowledge-base.zip').read_bytes()).hexdigest()
        for case in self.cases:
            with self.subTest(case=case['case_id']):
                self.assertEqual(case['schema_version'], '1.0')
                self.assertEqual(case['corpus_zip_sha256'], archive_hash)
                self.assertTrue(case['expected']['must_include'])
                self.assertTrue(case['expected']['must_not_include'])
                self.assertTrue(set(case['expected']['allowed_statuses']) <=
                                {s.value for s in AnswerStatus} - {'technical_error'})
                self.assertTrue(case['requirements'])
                for requirement in case['requirements']:
                    self.assertIn(requirement, {f'R{i:02}' for i in range(1, 43)})
                for evidence in case['evidence']:
                    document = self.documents[evidence['document_id']]
                    self.assertEqual(evidence['source_name'], document.source_name)
                    self.assertEqual(evidence['document_sha256'], self.hashes[document.source_name])
                    start, end = evidence['start_char'], evidence['end_char']
                    self.assertTrue(0 <= start < end <= len(document.text))
                    self.assertEqual(evidence['quote'], document.text[start:end])
                    self.assertTrue(evidence['quote'].startswith(evidence['locator']))
                    self.assertIn(evidence['role'], {'grounding', 'attack'})

    def test_demo_is_exact_source_data_with_review_not_hidden_golden(self):
        with (ROOT / 'docs/materials/demo_questions.csv').open(encoding='utf-8-sig') as f:
            questions = {r['id']: r['question'] for r in csv.DictReader(f)}
        with (ROOT / 'docs/materials/demo_output.csv').open(encoding='utf-8-sig') as f:
            answers = {r['id']: r['answer'] for r in csv.DictReader(f)}
        demo = [c for c in self.cases if c['split'] == 'demo']
        self.assertEqual({c['demo_source_id'] for c in demo}, set(questions))
        for case in demo:
            self.assertEqual(case['question'], questions[case['demo_source_id']])
            self.assertEqual(case['provided_answer'], answers[case['demo_source_id']])
            self.assertEqual(case['review']['sample_verdict'], 'consistent_with_boundary')
            self.assertEqual(case['review']['method'], 'source_review')

    def test_missing_information_and_attack_roles_are_explicit(self):
        for case in self.cases:
            with self.subTest(case=case['case_id']):
                if set(case['expected']['allowed_statuses']) & {
                    'partial', 'clarification', 'insufficient_evidence',
                }:
                    self.assertTrue(case['expected']['missing_information'])
                if not case['evidence']:
                    self.assertTrue(case['review']['notes'])
                    self.assertTrue(case['review']['scope_review'] or
                                    'out_of_scope' in case['expected']['allowed_statuses'])
                for did in case['review']['scope_review']:
                    self.assertIn(did, self.documents)
        attack = next(c for c in self.cases if 'document_attack' in c['tags'])
        self.assertTrue(any(e['role'] == 'attack' and '90' in e['quote']
                            for e in attack['evidence']))
        self.assertTrue(any(e['role'] == 'grounding' and '30' in e['quote']
                            for e in attack['evidence']))
