"""Fast, network-free engine harness. This never checks live DeepSeek quality."""

import argparse
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run_checks():
    from legal_client import ProxyClient
    from legal_config import Settings
    from legal_contracts import Claim, Document, DocumentKind, Passage, Query
    from legal_engine import answer
    from tests.fake_proxy import FakeProxy

    data = json.loads((ROOT / 'tests/fixtures/answers.json').read_text())
    documents = {d['document_id']: Document(**(d | {'kind': DocumentKind(d['kind'])}))
                 for d in data['documents']}
    passages = tuple(Passage(**p) for p in data['passages'])
    query = Query('offline-smoke', 'Когда платить по учебному договору С-01?')
    fixture = next(c['answer'] for c in data['cases'] if c['name'] == 'answered')
    draft = {k: fixture[k] for k in ('status', 'claims', 'missing_information',
                                    'clarification_question', 'reason')}
    # Explicit mapping: do not read ambient env, .env or real credentials.
    settings = Settings.from_env({
        'LLM_BASE_URL': 'https://offline.invalid/v1',
        'LLM_API_KEY': 'synthetic-local-only', 'LLM_MODEL': 'fixture-not-deepseek',
        'LLM_MAX_RETRIES': '2', 'LLM_RETRY_BASE_SECONDS': '0',
    })
    scenarios = [
        ('success', ['success', 'success'], 'answered', 2),
        ('empty', ['empty'], 'technical_error', 1),
        ('unauthorized', [401], 'technical_error', 1),
        ('rate_limit_recovery', [429, 'success', 'success'], 'answered', 3),
        ('server_error_recovery', [503, 'success', 'success'], 'answered', 3),
        ('server_error_exhausted', [500, 502, 503], 'technical_error', 3),
    ]
    results = []
    # MockTransport is the primary isolation; block sockets as a second guard.
    with patch.object(socket.socket, 'connect', side_effect=RuntimeError('Network disabled')), \
            patch.object(socket.socket, 'connect_ex', side_effect=RuntimeError('Network disabled')), \
            patch.object(socket, 'create_connection', side_effect=RuntimeError('Network disabled')):
        for name, steps, expected, calls in scenarios:
            fake = FakeProxy(steps, text=json.dumps(draft, ensure_ascii=False))
            try:
                with ProxyClient(settings, transport=fake.transport, clock=fake.clock,
                                 sleep=fake.clock.sleep) as client:
                    result = answer(query, client=client, documents=documents, passages=passages)
                result.validate_for(query, documents, {p.passage_id: p for p in passages})
                valid = (result.status.value == expected and fake.calls == calls
                         and not fake.steps and bool(result.to_submission_row()['answer']))
                if expected == 'answered':
                    valid = valid and result.claims == tuple(
                        # Compare against known fixture claims, not just a status string.
                        Claim(c['text'], tuple(c['passage_ids']))
                        for c in draft['claims'])
                if name == 'rate_limit_recovery':
                    valid = valid and fake.clock.delays == [1.0]
                results.append({'scenario': name, 'expected_status': expected,
                                'actual_status': result.status.value, 'calls': fake.calls,
                                'passed': valid})
            except Exception:
                # Do not dump provider errors, environment or arbitrary messages.
                results.append({'scenario': name, 'expected_status': expected,
                                'actual_status': 'harness_error', 'calls': fake.calls,
                                'passed': False})
    return {'task': 'D1-E3', 'mode': 'fixture', 'network': 'disabled',
            'real_deepseek_called': False, 'legal_quality_evaluated': False,
            'scope': 'Synthetic selected-context engine smoke, not batch/web/platform acceptance',
            'passed': all(r['passed'] for r in results), 'scenarios': results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Сохранить JSON-отчёт (без секретов)')
    args = parser.parse_args(argv)
    report = run_checks()
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
    print(text, end='')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
