"""The submission answer is generated greedily whatever TEMPERATURE the task passes."""

import unittest

from legal_batch import PROSE_TEMPERATURE, submission_settings
from legal_config import Settings


ENV = {'LLM_BASE_URL': 'https://offline.invalid/v1', 'LLM_API_KEY': 'test', 'LLM_MODEL': 'test-model'}


class SubmissionSettingsTests(unittest.TestCase):
    def test_prose_path_ignores_a_sampling_temperature(self):
        settings = Settings.from_env({**ENV, 'TEMPERATURE': '0.9', 'MAX_WORKERS': '4'})
        chosen = submission_settings(settings)
        self.assertEqual(chosen.temperature, PROSE_TEMPERATURE)
        self.assertEqual(chosen.max_workers, 4)
        self.assertEqual(settings.temperature, 0.9)

    def test_structured_path_keeps_the_configured_temperature(self):
        settings = Settings.from_env({**ENV, 'TEMPERATURE': '0.9', 'ANSWER_MODE': 'structured'})
        self.assertEqual(submission_settings(settings).temperature, 0.9)


if __name__ == '__main__':
    unittest.main()
