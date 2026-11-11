"""Evaluation labels are development data, never runtime inputs or ZIP assets."""

import ast
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

from scripts.build_submission import build_submission
from scripts.check_submission import check_submission
from scripts.submission_rules import ROOT, SUBMISSION_FILES, SubmissionError, validate_files


class RuntimeSeparationTests(unittest.TestCase):
    def test_labels_and_poisoned_demo_do_not_change_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source'
            source.mkdir()
            for name in SUBMISSION_FILES:
                shutil.copyfile(ROOT / name, source / name)
            output = Path(tmp) / 'submission.zip'
            build_submission(source, output)
            baseline = output.read_bytes()
            marker = 'EVAL_POISON_never_a_runtime_answer_749182'
            for name in ['eval/cases.jsonl', 'eval/submissions.csv',
                         'docs/materials/demo_questions.csv', 'docs/materials/demo_output.csv',
                         'tests/fixtures/answers.json']:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(marker)
            build_submission(source, output)
            self.assertEqual(output.read_bytes(), baseline)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(set(archive.namelist()), set(SUBMISSION_FILES))
                self.assertFalse(any(marker.encode() in archive.read(name)
                                     for name in archive.namelist()))
            # Extracted imports run with no eval, demo, fixtures or checkout available.
            check_submission(output)

    def test_core_cannot_import_eval_or_test_labels(self):
        files = {name: (ROOT / name).read_bytes() for name in SUBMISSION_FILES}
        for statement in ['import eval', 'from eval import cases',
                          'from tests.fixtures import answers']:
            with self.subTest(statement=statement):
                changed = dict(files)
                changed['legal_engine.py'] += ('\n' + statement + '\n').encode()
                with self.assertRaises(SubmissionError):
                    validate_files(changed)

    def test_runtime_sources_do_not_reference_label_fields_or_files(self):
        forbidden = ('cases.jsonl', 'demo_output.csv', 'demo_questions.csv',
                     '/eval/', 'tests/fixtures', 'provided_answer',
                     'must_include', 'must_not_include', 'demo_source_id')
        for name in SUBMISSION_FILES:
            if not name.endswith('.py'):
                continue
            tree = ast.parse((ROOT / name).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for value in forbidden:
                        self.assertNotIn(value, node.value, (name, value))
