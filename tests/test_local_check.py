"""The local harness is deterministic and cannot claim live-model validation."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.check_local import ROOT, main, run_checks


class LocalCheckTests(unittest.TestCase):
    def test_report_is_repeatable_and_explicit_about_fixture_scope(self):
        report = run_checks()
        self.assertEqual(report, run_checks())
        self.assertTrue(report['passed'])
        self.assertEqual(len(report['scenarios']), 6)
        self.assertFalse(report['real_deepseek_called'])
        self.assertFalse(report['legal_quality_evaluated'])
        self.assertEqual(report['mode'], 'fixture')

    def test_cli_ignores_ambient_secrets_and_runs_from_another_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'report.json'
            marker = 'DO_NOT_ECHO_AMBIENT_VALUE_859381'
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/check_local.py'), '--output', str(output)],
                cwd=tmp, env=os.environ | {'LLM_API_KEY': marker,
                                          'LLM_BASE_URL': 'invalid', 'LLM_MODEL': marker},
                text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(marker, result.stdout + result.stderr + output.read_text())
            self.assertEqual(json.loads(result.stdout), json.loads(output.read_text()))

    def test_cli_failure_has_nonzero_exit_code(self):
        with patch('scripts.check_local.run_checks', return_value={'passed': False}), \
                patch('builtins.print'):
            self.assertEqual(main([]), 1)
