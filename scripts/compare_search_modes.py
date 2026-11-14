import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PARAPHRASE_SHARED_WORDS = 1
_NUMBER = re.compile(r'(?:№\s*|\b[А-ЯA-Z]{1,3}-)\d|\b(?:ст\.|стать\w*|п\.|пункт\w*|ч\.|част\w*)\s*\d', re.I)


def categories(group, case, query, evidence):
    from legal_search import tokenize

    words = set(tokenize(query.question))
    quoted = {t for item in evidence for t in tokenize(item['quote']) if len(t) > 3}
    tags = set(case.get('tags', ()))
    result = []
    if _NUMBER.search(query.question):
        result.append('exact_numbers')
    if quoted and len(quoted & words) <= PARAPHRASE_SHARED_WORDS:
        result.append('paraphrase')
    if group == 'long-context-cases.jsonl' or 'conditions' in tags or case.get('missing_clause'):
        result.append('conditions_exceptions')
    return result


class Capture:
    payload = None

    def complete(self, messages, **kwargs):
        self.payload = json.loads(messages[1]['content'])
        raise RuntimeError('Retrieval audit stops before generation')


def structured(documents, passages, cases, **options):
    from legal_engine import RetrievalEngine
    from scripts.evaluate_routing import covered

    capture = Capture()
    engine = RetrievalEngine(tuple(documents.values()), passages, capture, **options)
    rows, timings = [], []
    for group, case, query, evidence in cases:
        capture.payload = None
        started = time.perf_counter()
        result = engine.answer(query)
        timings.append((time.perf_counter() - started) * 1000)
        payload = capture.payload or {}
        context = payload.get('context', [])
        missing = [i for i, item in enumerate(evidence) if not covered(item, context)]
        forbidden = sorted({p['document_id'] for p in context} & set(case.get('forbidden_document_ids', [])))
        gap = case.get('missing_clause')
        recognized = not gap or any(i['document_id'] == gap['document_id'] and i['number'] == gap['number']
                                    for i in payload.get('structural_context', {}).get('missing_clause_bodies', []))
        early = case.get('expected_early_status')
        ok = result.status.value == early if early else bool(context) and not missing and recognized
        rows.append({'case': f"{group}/{case['case_id']}", 'passed': bool(ok and not forbidden),
                     'evidence_total': len(evidence), 'evidence_missing': len(missing),
                     'context_characters': sum(len(p['text']) for p in context)})
    return rows, timings


def submission(documents, passages, cases, **options):
    from legal_contracts import DocumentKind
    from legal_engine import RetrievalEngine
    from legal_prose import ProseEngine
    from scripts.ablate_rerank import shown_law_passages
    from scripts.evaluate_routing import covered

    reranker = options.get('reranker')
    retrieval = RetrievalEngine(tuple(documents.values()), passages, None, **options)
    engine = ProseEngine(tuple(documents.values()), passages, None, retrieval=retrieval, reranker=reranker)
    rows, timings = [], []
    for group, case, query, evidence in cases:
        started = time.perf_counter()
        shown = shown_law_passages(documents, engine._law_passages_for(query, None))
        timings.append((time.perf_counter() - started) * 1000)
        context = [{'document_id': p.document_id, 'start': p.start, 'end': p.end} for p in shown]
        context += [{'document_id': d.document_id, 'start': 0, 'end': len(d.text)}
                    for d in documents.values() if d.kind is DocumentKind.COMPANY]
        missing = [i for i, item in enumerate(evidence) if not covered(item, context)]
        rows.append({'case': f"{group}/{case['case_id']}", 'passed': not missing,
                     'evidence_total': len(evidence), 'evidence_missing': len(missing)})
    return rows, timings


def summary(rows, timings, labels):
    def part(selected):
        return {'passed': sum(r['passed'] for r in selected), 'total': len(selected),
                'evidence_covered': sum(r['evidence_total'] - r['evidence_missing'] for r in selected),
                'evidence_total': sum(r['evidence_total'] for r in selected)}
    ordered = sorted(timings)
    result = part(rows)
    result['by_category'] = {name: part([r for r in rows if name in labels[r['case']]])
                             for name in ('exact_numbers', 'paraphrase', 'conditions_exceptions')}
    result['ms_per_question'] = {
        'median': round(ordered[len(ordered) // 2], 3) if ordered else None,
        'p95': round(ordered[math.ceil(len(ordered) * .95) - 1], 3) if ordered else None}
    result['failed_cases'] = [r['case'] for r in rows if not r['passed']]
    return result


def compare():
    import httpx
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import ConfigurationError, Settings
    from legal_loader import load_corpus
    from legal_observability import corpus_fingerprint
    from scripts.ablate_search import load_cases

    corpus = load_corpus(ROOT / 'docs/materials')
    documents = {d.document_id: d for d in corpus.documents}
    passages = chunk_documents(corpus.documents)
    cases, hashes = load_cases(documents)
    labels = {f"{g}/{c['case_id']}": categories(g, c, q, e) for g, c, q, e in cases}

    def vectors(request):
        texts = json.loads(request.content)['input']
        return httpx.Response(200, json={'data': [
            {'index': i, 'embedding': [v + 1 for v in hashlib.sha256(t.encode()).digest()[:8]]}
            for i, t in enumerate(texts)]})

    def reversed_order(request):
        size = len(json.loads(request.content)['documents'])
        return httpx.Response(200, json={'results': [{'index': i} for i in reversed(range(size))]})

    def settings(**models):
        return Settings('http://synthetic.invalid/v1', 'synthetic-ablation-only', 'fixture',
                        max_retries=0, **models)

    clients = {
        'hybrid_synthetic': lambda: ProxyClient(settings(embedding_model='fixture-hash-vectors'),
                                                transport=httpx.MockTransport(vectors)),
        'rerank_unavailable': lambda: ProxyClient(settings(reranker_model='fixture-reranker'),
                                                  transport=httpx.MockTransport(lambda r: httpx.Response(503))),
        'rerank_synthetic': lambda: ProxyClient(settings(reranker_model='fixture-reranker'),
                                                transport=httpx.MockTransport(reversed_order)),
    }
    from types import SimpleNamespace
    unavailable = SimpleNamespace(settings=SimpleNamespace(embedding_model=None))
    report_modes = {}
    for path, runner in (('structured', structured), ('submission', submission)):
        modes = {'bm25': summary(*runner(documents, passages, cases), labels),
                 'hybrid_unavailable': summary(*runner(documents, passages, cases, embedding_client=unavailable,
                                                       embedding_mode='hybrid'), labels)}
        for name, make in clients.items():
            with make() as client:
                options = ({'embedding_client': client, 'embedding_mode': 'hybrid'} if name.startswith('hybrid')
                           else {'reranker': client})
                modes[name] = summary(*runner(documents, passages, cases, **options), labels)
        for name, mode in modes.items():
            mode['regressed_vs_bm25'] = sorted(set(mode['failed_cases']) - set(modes['bm25']['failed_cases']))
            mode['improved_vs_bm25'] = sorted(set(modes['bm25']['failed_cases']) - set(mode['failed_cases']))
        report_modes[path] = modes
    live = {'status': 'not_run', 'live_verified': False}
    try:
        actual = Settings.from_env()
        live['status'] = ('ready_not_run' if actual.embedding_model or actual.reranker_model
                          else 'blocked_missing_embedding_and_reranker_model_ids')
    except ConfigurationError:
        live['status'] = 'blocked_missing_or_invalid_proxy_configuration'
    return {
        'task': 'D4-B2',
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'runtime_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in sorted(ROOT.glob('legal_*.py'))},
        'dataset_sha256': hashes, 'corpus_sha256': corpus_fingerprint(corpus),
        'cases': len(cases),
        'category_rules': {
            'exact_numbers': 'question names a document, article, part or clause number',
            'paraphrase': f'at most {PARAPHRASE_SHARED_WORDS} distinct evidence-quote word (len > 3) occurs in the question',
            'conditions_exceptions': "long-context cases, tag 'conditions' or an expected missing clause body"},
        'category_sizes': {name: sum(name in v for v in labels.values())
                           for name in ('exact_numbers', 'paraphrase', 'conditions_exceptions')},
        'paths': {'structured': 'RetrievalEngine context for the web pipeline',
                  'submission': 'legal_prose prompt: all company documents plus shown law passages'},
        'modes': report_modes,
        'synthetic_modes_measure_quality': False,
        'live': live,
        'decision': {'default': 'bm25', 'production_changed': False,
                     'switchable': {'hybrid': "RetrievalEngine(embedding_client=..., embedding_mode='hybrid')",
                                    'rerank': 'RetrievalEngine(reranker=...), ProseEngine(reranker=...)'}},
        'legal_quality_evaluated': False, 'platform_submission_made': False,
    }


def main():
    parser = argparse.ArgumentParser(description='BM25, hybrid and rerank on one frozen set')
    parser.add_argument('--output', type=Path, default=ROOT / 'eval/reports/search-ablation-d4.json')
    args = parser.parse_args()
    report = compare()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for path, modes in report['modes'].items():
        for name, mode in modes.items():
            print(path, name, mode['passed'], '/', mode['total'],
                  {k: f"{v['passed']}/{v['total']}" for k, v in mode['by_category'].items()},
                  mode['ms_per_question'], 'regressed:', len(mode['regressed_vs_bm25']))
    bm25 = report['modes']
    return int(any(bm25[p]['hybrid_unavailable']['failed_cases'] != bm25[p]['bm25']['failed_cases']
                   or bm25[p]['rerank_unavailable']['failed_cases'] != bm25[p]['bm25']['failed_cases']
                   for p in bm25))


if __name__ == '__main__':
    raise SystemExit(main())
