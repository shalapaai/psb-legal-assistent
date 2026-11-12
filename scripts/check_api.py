"""Explicit proxy smoke; default preflight never makes network requests."""

import argparse
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run_probe(env=None, *, live=False, transport=None):
    from legal_client import (
        AuthenticationError, DeadlineExceeded, ProtocolError, ProxyClient, RequestError,
    )
    from legal_config import ConfigurationError, Settings, _first

    env = os.environ if env is None else env
    groups = {'base_url': ('LLM_BASE_URL', 'OPENAI_BASE_URL', 'BASE_URL'),
              'api_key': ('LLM_API_KEY', 'OPENAI_API_KEY'),
              'generation_model': ('LLM_MODEL', 'OPENAI_MODEL', 'GEN_MODEL'),
              'embedding_model': ('EMB_MODEL',), 'reranker_model': ('RERANKER_MODEL',)}
    configured = {name: bool(_first(env, *aliases)) for name, aliases in groups.items()}
    mode = 'contract_test' if transport is not None else 'live' if live else 'preflight'
    endpoints = {name: {'status': 'not_run', 'request_attempted': False,
                        'contract_verified': False, 'live_verified': False}
                 for name in ('generation', 'embeddings', 'rerank')}
    report = {'task': 'D3-A1', 'checked_at_utc': datetime.now(timezone.utc).isoformat(),
              'mode': mode, 'status': 'blocked_missing_configuration',
              'configured': configured, 'endpoints': endpoints,
              'live_request_attempted': False, 'live_model_called': False,
              'legal_quality_evaluated': False, 'model_identity_confirmed': False,
              'platform_submission_made': False,
              'missing': [name for name in ('base_url', 'api_key', 'generation_model') if not configured[name]]}
    for endpoint, key in [('embeddings', 'embedding_model'), ('rerank', 'reranker_model')]:
        if not configured[key]:
            endpoints[endpoint]['status'] = 'blocked_missing_model_id'
    if report['missing']:
        endpoints['generation']['status'] = 'blocked_missing_configuration'
        return report
    try:
        settings = Settings.from_env(env)
    except ConfigurationError:
        report['status'] = 'blocked_invalid_configuration'
        return report
    if not live:
        report['status'] = 'ready_not_run'
        return report
    # A connectivity probe should not multiply calls during auth/rate-limit trouble.
    settings = replace(settings, max_retries=0, max_workers=1)
    operations = [('generation', lambda c, d: c.complete([
        {'role': 'user', 'content': 'Ответь одним словом: готово.'}], deadline=d))]
    if settings.embedding_model:
        operations.append(('embeddings', lambda c, d: c.embeddings(
            ['Срок оплаты договора.', 'Условия поставки товара.'], deadline=d)))
    if settings.reranker_model:
        operations.append(('rerank', lambda c, d: c.rerank('Срок оплаты',
            ['Оплата производится в течение пяти дней.', 'Адрес склада указан в договоре.'],
            top_n=2, deadline=d)))
    with ProxyClient(settings, transport=transport) as client:
        for name, operation in operations:
            item = endpoints[name]
            item['request_attempted'] = True
            if mode == 'live':
                report['live_request_attempted'] = True
                # An HTTP failure does not establish whether a model was invoked.
                if report['live_model_called'] is False:
                    report['live_model_called'] = None
            started = time.monotonic()
            try:
                result = operation(client, started + min(30, settings.operation_timeout_seconds))
                item.update(status='passed', contract_verified=True, live_verified=mode == 'live')
                if name == 'generation':
                    item['response_characters'] = len(result.text)
                    item['usage_present'] = result.usage is not None
                    if mode == 'live':
                        report['live_model_called'] = True
                elif name == 'embeddings':
                    item.update(vectors=len(result), dimensions=len(result[0]))
                else:
                    item['results'] = len(result)
            except AuthenticationError:
                item['status'] = 'blocked_access_denied'
            except DeadlineExceeded:
                item['status'] = 'failed_deadline'
            except ProtocolError:
                item['status'] = 'failed_protocol'
            except RequestError as exc:
                item.update(status='failed_http_or_transport', http_status=exc.status_code)
            except Exception:
                # Never include exception text, URLs, raw provider responses or headers.
                item['status'] = 'failed_unexpected'
            item['elapsed_seconds'] = round(time.monotonic() - started, 3)
            if item['status'] == 'blocked_access_denied':
                # Same proxy/key: do not repeat a rejected credential on optional endpoints.
                for remaining, _ in operations:
                    if not endpoints[remaining]['request_attempted']:
                        endpoints[remaining]['status'] = 'blocked_access_denied'
                break
    attempted = [v for v in endpoints.values() if v['request_attempted']]
    if any(v['status'] != 'passed' for v in attempted):
        report['status'] = 'failed'
    elif all(v['contract_verified'] for v in endpoints.values()):
        report['status'] = 'passed'
    else:
        report['status'] = 'partial_optional_unconfirmed'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Actually call configured organiser proxy')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    report = run_probe(live=args.live)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report['status'].startswith('blocked'):
        return 2
    return int(report['status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
