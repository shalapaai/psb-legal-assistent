import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def hard_cases(documents, cases):
    from legal_prose import FULL_LAW_DOCUMENT_CHARS

    long_laws = {did for did, d in documents.items()
                 if d.kind.value == 'law' and len(d.text) > FULL_LAW_DOCUMENT_CHARS}
    result = []
    for group, case, query, evidence in cases:
        items = [e for e in evidence if e['document_id'] in long_laws]
        if items:
            result.append((group, case, query, items))
    return tuple(result), long_laws


def shown_law_passages(documents, law_passages):
    from legal_prose import FULL_LAW_DOCUMENT_CHARS, LAW_CONTEXT_CHARS

    by_document = {}
    for passage in law_passages:
        by_document.setdefault(passage.document_id, []).append(passage)
    shown, size = [], 0
    for document_id, selected in by_document.items():
        document = documents[document_id]
        body = (len(document.text) if len(document.text) <= FULL_LAW_DOCUMENT_CHARS
                else sum(len(p.text) for p in selected))
        if size + body > LAW_CONTEXT_CHARS and shown:
            continue
        shown.extend(selected)
        size += body
    return shown


def evaluate(documents, passages, cases, *, reranker=None):
    from legal_engine import RetrievalEngine
    from legal_prose import ProseEngine
    from scripts.evaluate_routing import covered

    retrieval = RetrievalEngine(tuple(documents.values()), passages, None, reranker=reranker)
    engine = ProseEngine(tuple(documents.values()), passages, None, retrieval=retrieval, reranker=reranker)
    rows, timings = [], []
    for group, case, query, evidence in cases:
        started = time.perf_counter()
        shown = shown_law_passages(documents, engine._law_passages_for(query, None))
        timings.append((time.perf_counter() - started) * 1000)
        context = [{'document_id': p.document_id, 'start': p.start, 'end': p.end} for p in shown]
        missing = [i for i, item in enumerate(evidence) if not covered(item, context)]
        rows.append({'group': group, 'case_id': case['case_id'], 'evidence_total': len(evidence),
                     'evidence_missing': missing, 'passed': not missing})
    timings.sort()
    outcomes = []
    for index in (retrieval._index, retrieval._law_index, engine._law_index):
        outcomes.extend(getattr(index, 'outcomes', ()))
    return {'passed': sum(r['passed'] for r in rows), 'total': len(rows),
            'evidence_covered': sum(r['evidence_total'] - len(r['evidence_missing']) for r in rows),
            'evidence_total': sum(r['evidence_total'] for r in rows),
            'context_assembly_ms': {'median': round(timings[len(timings) // 2], 3) if timings else None,
                                    'max': round(timings[-1], 3) if timings else None},
            'rerank_calls': sum(o.status == 'reranked' for o in outcomes),
            'rerank_fallbacks': sum(o.status == 'fallback_bm25' for o in outcomes),
            'cases': rows}


def oracle(documents, passages, cases, pool):
    from legal_prose import LAW_PASSAGES_PER_QUERY
    from legal_search import SearchIndex

    laws = [d for d in documents.values() if d.kind.value == 'law']
    ids = {d.document_id for d in laws}
    index = SearchIndex(laws, [p for p in passages if p.document_id in ids])
    reachable, beyond = [], []
    for group, case, query, evidence in cases:
        hits = index.search(query.question, top_k=pool)
        ranked = [index.passage(h.passage_id) for h in hits]
        for item in evidence:
            ranks = [i for i, p in enumerate(ranked) if p.document_id == item['document_id']
                     and p.start < item['end_char'] and p.end > item['start_char']]
            if not ranks:
                beyond.append(f"{group}/{case['case_id']}")
            elif ranks[0] >= LAW_PASSAGES_PER_QUERY:
                reachable.append(f"{group}/{case['case_id']}")
    return {'pool': pool, 'top_k_in_prompt': LAW_PASSAGES_PER_QUERY,
            'evidence_in_pool_below_top_k': sorted(set(reachable)),
            'evidence_outside_pool': sorted(set(beyond))}


def comparison(baseline, candidate):
    before = {(r['group'], r['case_id']): r['passed'] for r in baseline['cases']}
    after = {(r['group'], r['case_id']): r['passed'] for r in candidate['cases']}
    return {'regressed_cases': [f'{g}/{c}' for (g, c), ok in before.items() if ok and not after.get((g, c))],
            'improved_cases': [f'{g}/{c}' for (g, c), ok in before.items() if not ok and after.get((g, c))]}


def compare(*, live=False):
    import httpx
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import ConfigurationError, Settings
    from legal_loader import load_corpus
    from legal_observability import corpus_fingerprint
    from legal_rerank import CANDIDATE_POOL, STARTER_DEFAULT_MODEL
    from scripts.ablate_search import load_cases

    corpus = load_corpus(ROOT / 'docs/materials')
    documents = {d.document_id: d for d in corpus.documents}
    passages = chunk_documents(corpus.documents)
    cases, hashes = load_cases(documents)
    hard, long_laws = hard_cases(documents, cases)

    def settings(model):
        return Settings('http://synthetic.invalid/v1', 'synthetic-ablation-only', 'fixture',
                        reranker_model=model, max_retries=0)

    def reversed_order(request):
        size = len(json.loads(request.content)['documents'])
        return httpx.Response(200, json={'results': [{'index': i, 'relevance_score': float(i)}
                                                     for i in reversed(range(size))]})

    modes = {'bm25': evaluate(documents, passages, hard)}
    with ProxyClient(settings(STARTER_DEFAULT_MODEL),
                     transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        modes['starter_default_model'] = evaluate(documents, passages, hard, reranker=client)
    with ProxyClient(settings('fixture-reranker'),
                     transport=httpx.MockTransport(lambda r: httpx.Response(503))) as client:
        modes['rerank_unavailable'] = evaluate(documents, passages, hard, reranker=client)
    with ProxyClient(settings('fixture-reranker'),
                     transport=httpx.MockTransport(reversed_order)) as client:
        modes['rerank_synthetic_reversed'] = evaluate(documents, passages, hard, reranker=client)
    modes['rerank_synthetic_reversed']['semantic_quality_evaluated'] = False
    report = {
        'task': 'D4-B1',
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'runtime_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in sorted(ROOT.glob('legal_*.py'))},
        'dataset_sha256': hashes, 'corpus_sha256': corpus_fingerprint(corpus),
        'scope': ('Submission path (legal_prose) law context: grounding spans in long laws, '
                  'where passages are selected; company documents and short laws go to the prompt whole'),
        'hard_candidates': {'long_law_documents': sorted(documents[d].source_name for d in long_laws),
                            'cases': len(hard), 'evidence_spans': sum(len(e) for *_, e in hard),
                            'all_cases': len(cases)},
        'parameters': {'candidate_pool': CANDIDATE_POOL, 'exact_document_number_first': True,
                       'starter_default_refused': STARTER_DEFAULT_MODEL},
        'oracle_upper_bound': oracle(documents, passages, hard, CANDIDATE_POOL),
        'modes': modes,
        'live': {'status': 'not_run', 'request_attempted': False, 'live_verified': False},
        'legal_quality_evaluated': False, 'platform_submission_made': False,
    }
    report['comparisons'] = {name: comparison(modes['bm25'], mode)
                             for name, mode in modes.items() if name != 'bm25'}
    try:
        actual = Settings.from_env()
    except ConfigurationError:
        report['live']['status'] = 'blocked_missing_or_invalid_proxy_configuration'
        return report
    if not actual.reranker_model:
        report['live']['status'] = 'blocked_missing_reranker_model_id'
        return report
    if live:
        with ProxyClient(actual) as client:
            measured = evaluate(documents, passages, hard, reranker=client)
        modes['rerank_live'] = measured
        report['comparisons']['rerank_live'] = comparison(modes['bm25'], measured)
        verified = measured['rerank_calls'] > 0
        report['live'].update(status='measured_requires_review' if verified else 'failed_bm25_fallback',
                              request_attempted=True, live_verified=verified)
    return report


def main():
    parser = argparse.ArgumentParser(description='Reranker experiment on hard law candidates')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'eval/ablation-rerank.json')
    args = parser.parse_args()
    report = compare(live=args.live)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'hard_candidates': report['hard_candidates'], 'live': report['live'],
                      'oracle': report['oracle_upper_bound'],
                      'modes': {n: {k: v for k, v in m.items() if k != 'cases'}
                                for n, m in report['modes'].items()}}, ensure_ascii=False, indent=1))
    modes = report['modes']
    for name in ('starter_default_model', 'rerank_unavailable'):
        if modes[name]['cases'] != modes['bm25']['cases']:
            return 1
    if args.live:
        return 2 if report['live']['status'].startswith('blocked') else int(not report['live']['live_verified'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
