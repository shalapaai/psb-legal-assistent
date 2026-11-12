"""Prove adapter parity against independent fixtures and deliberate regressions."""

from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.check_adapter_parity import ROOT, Step, fixture_cases, main, run_checks


class AdapterParityTests(unittest.TestCase):
    def cases(self):
        data = json.loads((ROOT / 'tests/fixtures/answers.json').read_text())
        return fixture_cases(data)

    def test_all_statuses_facts_sources_and_order_match(self):
        report = run_checks()
        self.assertTrue(report['passed'])
        self.assertEqual(report['cases'], 14)
        self.assertEqual(report['comparisons'], 28)
        self.assertEqual({r['expected_status'] for r in report['results']}, {
            'answered', 'partial', 'clarification', 'insufficient_evidence',
            'refused_illegal', 'out_of_scope', 'technical_error',
        })
        self.assertTrue(report['order_independent'])
        self.assertTrue(all(all(row['checks'].values()) for row in report['results']))
        self.assertFalse(report['live_model_called'])
        self.assertFalse(report['live_web_run'])
        self.assertFalse(report['legal_quality_evaluated'])
        self.assertEqual(report['network'], 'disabled')
        self.assertEqual(report['web_transport'], 'in_process_asgi')
        self.assertGreater(report['synthetic_model_requests'], 0)

    def test_report_is_deterministic(self):
        self.assertEqual(run_checks(), run_checks())

    def test_equal_but_wrong_facts_fail_independent_oracle(self):
        cases = self.cases()
        first = cases[0]
        original = first.steps[0].response
        wrong = original | {'claims': [original['claims'][0] | {
            'text': 'Оплата производится до поставки.',
        }]}
        cases = (replace(first, steps=(Step('generation', wrong), first.steps[1])),) + cases[1:]
        report = run_checks(cases)
        self.assertFalse(report['passed'])
        rows = [r for r in report['results'] if r['case'] == first.name]
        self.assertTrue(all(r['checks']['adapters_equal'] for r in rows))
        self.assertTrue(all(not r['checks']['batch_claims'] and not r['checks']['web_claims'] for r in rows))

    def test_web_text_divergence_is_detected_even_with_same_facts_and_sources(self):
        from web.api.main import ApiService

        original = ApiService.answer
        def altered(service, query):
            return replace(original(service, query), answer_text='Подменённый текст ответа.')
        with patch.object(ApiService, 'answer', altered):
            report = run_checks()
        self.assertFalse(report['passed'])
        self.assertTrue(all(not r['checks']['adapters_equal'] for r in report['results']))
        self.assertTrue(all(r['checks']['web_claims'] and r['checks']['web_sources'] for r in report['results']))

    def test_web_quote_substitution_is_detected_by_original_source(self):
        from web.api.main import ApiService

        original = ApiService.answer
        def altered(service, query):
            answer = original(service, query)
            if answer.sources:
                sources = (replace(answer.sources[0], quote='Подменённая цитата.'),) + answer.sources[1:]
                answer = replace(answer, sources=sources)
            return answer
        with patch.object(ApiService, 'answer', altered):
            report = run_checks()
        self.assertFalse(report['passed'])
        self.assertTrue(any(not r['checks']['sources_roundtrip'] for r in report['results']))
        self.assertTrue(any(not r['checks']['web_sources'] for r in report['results']))

    def test_batch_losing_history_is_detected_even_if_scripted_answer_stays_same(self):
        import legal_batch

        original = legal_batch.read_queries
        def without_history(path):
            return tuple(replace(query, history=()) for query in original(path))
        with patch.object(legal_batch, 'read_queries', without_history):
            report = run_checks()
        self.assertFalse(report['passed'])
        self.assertTrue(any(not row['checks']['inputs_match'] for row in report['results']))
        self.assertTrue(any(not row['checks']['inputs_valid'] for row in report['results']))

    def test_hidden_request_counter_is_detected_by_order_reversal(self):
        from legal_engine import RetrievalEngine

        original = RetrievalEngine.answer
        def stateful(engine, query):
            answer = original(engine, query)
            engine.test_request_counter = getattr(engine, 'test_request_counter', 0) + 1
            return replace(answer, answer_text=answer.answer_text + f' Позиция {engine.test_request_counter}.')
        with patch.object(RetrievalEngine, 'answer', stateful):
            report = run_checks()
        self.assertFalse(report['passed'])
        self.assertFalse(report['order_independent'])
        self.assertTrue(all(r['checks']['adapters_equal'] for r in report['results']))

    def test_leaking_context_is_detected_even_when_scripted_answers_do_not_change(self):
        from legal_client import ProxyClient

        original = ProxyClient.complete
        def leaking(client, messages, *, deadline=None):
            client.test_context_counter = getattr(client, 'test_context_counter', 0) + 1
            payload = json.loads(messages[1]['content'])
            if payload['context']:
                extra = payload['context'][0] | {
                    'passage_id': f'leaked-context-{client.test_context_counter}',
                }
                payload['context'] = payload['context'] + [extra]
            messages = [messages[0], messages[1] | {'content': json.dumps(payload)}]
            return original(client, messages, deadline=deadline)
        with patch.object(ProxyClient, 'complete', leaking):
            report = run_checks()
        self.assertFalse(report['passed'])
        self.assertTrue(report['order_independent_answers'])
        self.assertFalse(report['order_independent_contexts'])
        self.assertTrue(all(r['checks']['adapters_equal'] for r in report['results']))

    def test_cli_works_outside_checkout_without_ambient_model_access_or_secret_leaks(self):
        marker = 'PRIVATE_AMBIENT_VALUE_not_for_report_4819'
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'report.json'
            result = subprocess.run([
                sys.executable, str(ROOT / 'scripts/check_adapter_parity.py'), '--output', str(output),
            ], cwd=tmp, env=os.environ | {'LLM_BASE_URL': 'invalid', 'LLM_API_KEY': marker,
                                        'LLM_MODEL': marker},
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            text = output.read_text()
            self.assertNotIn(marker, text + result.stdout + result.stderr)
            self.assertNotIn('PRIVATE_SYNTHETIC_PROVIDER_BODY', text + result.stdout + result.stderr)
            self.assertTrue(json.loads(text)['passed'])

    def test_failed_comparison_has_nonzero_cli_exit_code(self):
        with patch('scripts.check_adapter_parity.run_checks', return_value={'passed': False}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(main([]), 1)

    def test_repeated_ids_are_rejected_before_adapter_runs(self):
        case = self.cases()[0]
        with self.assertRaises(ValueError):
            run_checks((case, case))
