"""Evaluation labels must not reach the engine; offline runs cannot claim quality."""

import os
import unittest
from unittest.mock import patch

from eval.run_eval import run


class QualityBaselineTests(unittest.TestCase):
    def test_offline_coverage_has_no_fake_quality_metrics(self):
        report = run('development')
        self.assertEqual(report['cases'], 36)
        self.assertFalse(report['live_model_called'])
        self.assertFalse(report['legal_quality_evaluated'])
        self.assertIsNone(report['false_refusals'])
        self.assertEqual(report['results'], [])
        self.assertTrue(report['blocker'])

    def test_demo_is_separate(self):
        self.assertEqual(run('demo')['cases'], 18)

    def test_live_mode_requires_explicit_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                run('development', live=True)
