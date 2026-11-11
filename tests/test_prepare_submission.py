"""Release candidates bind archive bytes to committed runtime files."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts.prepare_submission import prepare_submission
from scripts.submission_rules import ROOT, SUBMISSION_FILES


class PrepareTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        for name in SUBMISSION_FILES:
            shutil.copyfile(ROOT / name, self.repo / name)
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'runtime')
        self.commit = self.git('rev-parse', 'HEAD').strip()
        self.enterContext(patch('scripts.prepare_submission.ROOT', self.repo))
        self.output = self.root / 'artifacts'

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)

    def test_snapshot_ignores_working_tree_and_records_exact_hash(self):
        original = (self.repo / 'solution.py').read_bytes()
        (self.repo / 'solution.py').write_text('UNCOMMITTED CHANGE')
        (self.repo / '.env').write_text('PRIVATE_VALUE_NOT_FOR_ARCHIVE')
        destination = prepare_submission(self.commit, self.output)
        package = destination / 'submission.zip'
        with zipfile.ZipFile(package) as archive:
            self.assertEqual(archive.read('solution.py'), original)
            self.assertEqual(set(archive.namelist()), set(SUBMISSION_FILES))
        manifest = json.loads((destination / 'manifest.json').read_text())
        self.assertEqual(manifest['source_commit'], self.commit)
        self.assertEqual(manifest['artifact_sha256'], hashlib.sha256(package.read_bytes()).hexdigest())
        self.assertEqual(manifest['status'], 'prepared_not_submitted')
        self.assertEqual(manifest['platform_quota'], 'not_checked')
        self.assertIsNone(manifest['platform_submission_id'])
        self.assertTrue(manifest['prepared_at_msk'].endswith('+03:00'))

    def test_existing_candidate_cannot_be_overwritten(self):
        destination = prepare_submission(self.commit, self.output)
        original = (destination / 'submission.zip').read_bytes()
        with self.assertRaises(ValueError):
            prepare_submission(self.commit, self.output)
        self.assertEqual((destination / 'submission.zip').read_bytes(), original)

    def test_invalid_revision_produces_no_artifact(self):
        with self.assertRaises(subprocess.CalledProcessError):
            prepare_submission('unknown-revision', self.output)
        self.assertFalse(self.output.exists())
