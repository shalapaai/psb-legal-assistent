"""Reproducible public-set evaluation; offline evidence coverage is not answer quality."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(split, live=False):
    from legal_batch import _query
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import Settings
    from legal_engine import RetrievalEngine
    from legal_loader import load_corpus
    from scripts.evaluate_routing import evaluate

    dataset = ROOT / 'eval/cases.jsonl'
    cases = [json.loads(line) for line in dataset.read_text().splitlines()
             if json.loads(line)['split'] == split]
    report = {'task': 'D2-E3', 'split': split, 'cases': len(cases),
              'dataset_sha256': hashlib.sha256(dataset.read_bytes()).hexdigest(),
              'corpus_sha256': hashlib.sha256((ROOT / 'docs/materials/knowledge-base.zip').read_bytes()).hexdigest(),
              'live_model_called': False, 'legal_quality_evaluated': False,
              'platform_score': None, 'results': [], 'unsupported_claims': None,
              'false_refusals': None, 'missing_conditions': None,
              'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'runtime_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(ROOT.glob('legal_*.py'))}}
    if not live:
        coverage = evaluate()
        report.update(source_commit=coverage['base_commit'], runtime_sha256=coverage['runtime_sha256'],
                      status=('local_gate_passed_live_quality_unmeasured' if all(
                          g['passed'] == g['total'] for g in coverage['groups'].values())
                          else 'coverage_gaps_live_quality_unmeasured'),
                      blocker='Организаторы предоставляют прокси контейнеру платформы; локальный доступ не подтверждён.',
                      evidence_coverage=coverage['groups'], review_required=True)
        return report
    settings = Settings.from_env()
    corpus = load_corpus(ROOT / 'docs/materials')
    with ProxyClient(settings) as client:
        engine = RetrievalEngine(corpus.documents, chunk_documents(corpus.documents), client,
                                 top_k=settings.top_k)
        for index, case in enumerate(cases):
            query = _query(f'evaluation-{index:04}', case['question'])
            started = time.monotonic()
            answer = engine.answer(query)
            report['results'].append({'case_id': case['case_id'], 'answer': answer.to_dict(),
                                      'latency_seconds': round(time.monotonic() - started, 3)})
    report.update(status='live_answers_pending_review', live_model_called=True,
                  model=settings.model, review_required=True,
                  parameters={'top_k': settings.top_k, 'max_tokens': settings.max_tokens,
                              'temperature': settings.temperature},
                  technical_errors=sum(r['answer']['status'] == 'technical_error' for r in report['results']))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split', choices=('demo', 'development'), default='development')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = run(args.split, args.live)
    except Exception:
        parser.exit(2, 'Прогон не завершён: проверьте корпус и конфигурацию разрешённого прокси.\n')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    if args.live:
        path = args.output.with_suffix('.review.csv')
        with path.open('w', newline='') as stream:
            writer = csv.writer(stream, lineterminator='\n')
            writer.writerow(['case_id', 'unsupported_claims', 'false_refusal', 'missing_conditions', 'notes'])
            writer.writerows([r['case_id'], '', '', '', ''] for r in report['results'])
    print(json.dumps({k: report[k] for k in ('status', 'cases', 'live_model_called', 'legal_quality_evaluated')}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
