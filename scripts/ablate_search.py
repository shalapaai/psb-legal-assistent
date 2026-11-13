"""Frozen source-coverage ablation; synthetic vectors are never a quality verdict."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATASETS = ('cases.jsonl', 'routing-cases.jsonl', 'long-context-cases.jsonl')


def load_cases(documents):
    from legal_batch import _query
    from legal_contracts import Message, MessageRole, Query

    cases, hashes = [], {}
    for name in DATASETS:
        path = ROOT / 'eval' / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        for line in path.read_text().splitlines():
            case = json.loads(line)
            if name == 'cases.jsonl':
                if case['split'] not in {'demo', 'development'}:
                    continue
                if set(case['expected']['allowed_statuses']) <= {'clarification', 'refused_illegal', 'out_of_scope'}:
                    continue
                query = _query('ablation-audit', case['question'])
            else:
                query = Query('ablation-audit', case['question'], history=tuple(
                    Message(MessageRole(m['role']), m['content']) for m in case.get('history', [])),
                    document_ids=tuple(case.get('document_ids', [])))
            evidence = [e for e in case['evidence'] if e.get('role', 'grounding') == 'grounding']
            for item in evidence:
                if documents[item['document_id']].text[item['start_char']:item['end_char']] != item['quote']:
                    raise ValueError('Frozen evidence no longer matches original source')
            cases.append((name, case, query, evidence))
    return tuple(cases), hashes


def evaluate_mode(documents, passages, cases, *, embedding_client=None, deadline=None):
    from legal_engine import RetrievalEngine
    from scripts.evaluate_routing import covered

    class Capture:
        payload = None

        def complete(self, messages, **kwargs):
            self.payload = json.loads(messages[1]['content'])
            raise RuntimeError('Retrieval audit stops before real generation')

    capture = Capture()
    started = time.perf_counter()
    engine = RetrievalEngine(documents, passages, capture, embedding_client=embedding_client,
                             embedding_deadline=deadline, embedding_mode='hybrid')
    build_ms = (time.perf_counter() - started) * 1000
    uses = []
    if embedding_client is not None:
        # Observe whether the vector branch actually returned usable ranks;
        # never replace its results, inputs, corpus or the fusion algorithm.
        original = engine._index.embeddings.search
        def observe(*args, **kwargs):
            result = original(*args, **kwargs)
            uses.append(result is not None)
            return result
        engine._index.embeddings.search = observe
    rows, timings = [], []
    for group, case, query, evidence in cases:
        if deadline is not None and time.monotonic() >= deadline:
            break
        capture.payload = None
        started = time.perf_counter()
        result = engine.answer(query, deadline=deadline)
        timings.append((time.perf_counter() - started) * 1000)
        payload = capture.payload or {}
        context = payload.get('context', [])
        selected = {p['document_id'] for p in context}
        missing = [i for i, item in enumerate(evidence) if not covered(item, context)]
        forbidden = sorted(selected & set(case.get('forbidden_document_ids', [])))
        gap = case.get('missing_clause')
        recognized = not gap or any(item['document_id'] == gap['document_id'] and item['number'] == gap['number']
            for item in payload.get('structural_context', {}).get('missing_clause_bodies', []))
        early = case.get('expected_early_status')
        core_pass = result.status.value == early if early else bool(context) and not missing and recognized
        characters = sum(len(p['text']) for p in context)
        rows.append({'group': group, 'case_id': case['case_id'],
                     'passed': bool(core_pass and not forbidden and characters <= 32_000),
                     'evidence_total': len(evidence), 'evidence_missing': missing,
                     'forbidden_documents': forbidden, 'missing_body_recognized': bool(recognized),
                     'context_characters': characters})
    groups = {}
    for name in DATASETS:
        group = [r for r in rows if r['group'] == name]
        groups[name] = {'passed': sum(r['passed'] for r in group), 'total': len(group),
            'evidence_covered': sum(r['evidence_total'] - len(r['evidence_missing']) for r in group),
            'evidence_total': sum(r['evidence_total'] for r in group),
            'forbidden_cases': sum(bool(r['forbidden_documents']) for r in group),
            'unrecognized_missing_bodies': sum(not r['missing_body_recognized'] for r in group)}
    return {'complete_dataset': len(rows) == len(cases), 'groups': groups,
            'passed': sum(r['passed'] for r in rows), 'total': len(rows),
            'index_build_ms': round(build_ms, 3),
            'retrieval_and_message_assembly_ms': {
                'total': round(sum(timings), 3),
                'median': round(sorted(timings)[len(timings) // 2], 3) if timings else None,
                'p95': round(sorted(timings)[math.ceil(len(timings) * .95) - 1], 3) if timings else None},
            'vector_index_status': engine._index.embeddings.status if embedding_client is not None else 'not_requested',
            'embedding_build_requests': engine._index.embeddings.build_requests if embedding_client is not None else 0,
            'vector_used_queries': sum(uses), 'bm25_fallback_queries': sum(not used for used in uses),
            'mean_context_characters': round(sum(r['context_characters'] for r in rows) / len(rows)) if rows else 0,
            'cases': rows}


def comparison(baseline, candidate):
    original = {(r['group'], r['case_id']): r for r in baseline['cases']}
    measured = {(r['group'], r['case_id']): r for r in candidate['cases']}
    return {'regressed_cases': [f'{g}/{c}' for (g, c), row in original.items()
                if (g, c) in measured and row['passed'] and not measured[g, c]['passed']],
            'improved_cases': [f'{g}/{c}' for (g, c), row in original.items()
                if (g, c) in measured and not row['passed'] and measured[g, c]['passed']],
            'not_evaluated_cases': [f'{g}/{c}' for g, c in original if (g, c) not in measured],
            'complete_dataset': candidate['complete_dataset']}


def compare(*, live=False):
    import httpx
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import ConfigurationError, Settings
    from legal_loader import load_corpus
    from legal_observability import corpus_fingerprint

    corpus = load_corpus(ROOT / 'docs/materials')
    passages = chunk_documents(corpus.documents)
    cases, hashes = load_cases({d.document_id: d for d in corpus.documents})
    baseline = evaluate_mode(corpus.documents, passages, cases)
    unavailable = SimpleNamespace(settings=SimpleNamespace(embedding_model=None))
    fallback = evaluate_mode(corpus.documents, passages, cases, embedding_client=unavailable)
    calls = []
    def synthetic(request):
        texts = json.loads(request.content)['input']
        calls.append(len(texts))
        return httpx.Response(200, json={'data': [
            {'index': i, 'embedding': [v + 1 for v in hashlib.sha256(text.encode()).digest()[:8]]}
            for i, text in reversed(tuple(enumerate(texts)))]})
    settings = Settings('http://synthetic.invalid/v1', 'synthetic-ablation-only', 'fixture',
                        embedding_model='fixture-hash-vectors', max_retries=0)
    with ProxyClient(settings, transport=httpx.MockTransport(synthetic)) as client:
        mock = evaluate_mode(corpus.documents, passages, cases, embedding_client=client)
    mock.update(semantic_quality_evaluated=False, transport='httpx.MockTransport',
                embedding_requests=len(calls), queries_or_batches_sizes=calls)
    report = {'task': 'D3-B3', 'source_commit': subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'source_commit_scope': 'base_HEAD; actual working code bound by runtime_sha256',
        'runtime_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(ROOT.glob('legal_*.py'))},
        'dataset_sha256': hashes, 'corpus_sha256': corpus_fingerprint(corpus),
        'scope': 'Frozen source spans, conditions and routing; not LLM judge quality',
        'parameters': {'top_k': 4, 'fusion': 'sum(1 / (60 + rank))',
                       'candidate_pool': 'max(20, 4 * top_k)', 'exact_document_number_first': True},
        'modes': {'bm25': baseline, 'hybrid_no_access': fallback, 'hybrid_synthetic': mock},
        'live': {'status': 'not_run', 'request_attempted': False},
        'decision': {'selected_mode': 'bm25', 'production_changed': False,
                     'reason': 'No measured real-embedding improvement; synthetic ranks cannot justify enabling hybrid.'},
        'legal_quality_evaluated': False, 'platform_submission_made': False}
    report['comparisons'] = {name: comparison(baseline, mode)
                            for name, mode in report['modes'].items() if name != 'bm25'}
    try:
        actual_settings = Settings.from_env()
    except ConfigurationError:
        report['live']['status'] = 'blocked_missing_or_invalid_proxy_configuration'
        return report
    if not actual_settings.embedding_model:
        report['live']['status'] = 'blocked_missing_embedding_model_id'
        return report
    if live:
        with ProxyClient(actual_settings) as client:
            actual = evaluate_mode(corpus.documents, passages, cases, embedding_client=client,
                                   deadline=time.monotonic() + 90)
        report['modes']['hybrid_live'] = actual
        status = ('measured_requires_review' if actual['vector_used_queries'] and actual['complete_dataset']
                  else 'incomplete_dataset' if not actual['complete_dataset'] else 'failed_vector_branch_bm25_fallback')
        report['live'].update(status=status, request_attempted=actual['embedding_build_requests'] > 0,
                              complete_dataset=actual['complete_dataset'])
        report['comparisons']['hybrid_live'] = comparison(baseline, actual)
        report['decision']['reason'] = 'Live measurements recorded; review regressions, fallback and latency before any production switch.'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'eval/ablation-search.json')
    args = parser.parse_args()
    report = compare(live=args.live)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'decision': report['decision'], 'live': report['live'], 'modes': {
        name: {k: v for k, v in value.items() if k not in {'cases', 'queries_or_batches_sizes'}}
        for name, value in report['modes'].items()}}, ensure_ascii=False))
    if not report['modes']['bm25']['complete_dataset'] or report['modes']['bm25']['passed'] != report['modes']['bm25']['total']:
        return 1
    if report['modes']['bm25']['cases'] != report['modes']['hybrid_no_access']['cases']:
        return 1
    if args.live:
        if report['live']['status'].startswith('blocked'):
            return 2
        return int(report['live']['status'] != 'measured_requires_review')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
