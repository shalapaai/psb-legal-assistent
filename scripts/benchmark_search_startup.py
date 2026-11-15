"""Compare fresh offline search startup and development contexts with a Git baseline."""

import argparse
import hashlib
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def worker(source):
    import resource
    from datetime import date

    sys.path.insert(0, str(source))
    started = time.perf_counter()
    from legal_loader import load_corpus
    from legal_chunks import chunk_documents
    from legal_engine import RetrievalEngine
    from legal_prose import ProseEngine
    from legal_history import parse_question

    imported = time.perf_counter()
    corpus = load_corpus(source / 'docs/materials')
    loaded = time.perf_counter()
    passages = chunk_documents(corpus.documents)
    chunked = time.perf_counter()
    retrieval = RetrievalEngine(corpus.documents, passages)
    indexed = time.perf_counter()
    prose = ProseEngine(corpus.documents, passages, None, retrieval=retrieval, today=date(2026, 11, 15))
    ready = time.perf_counter()
    rss_scale = 1 if sys.platform == 'darwin' else 1024
    startup_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * rss_scale
    fingerprint = hashlib.sha256()
    count = 0
    for line in (source / 'eval/cases.jsonl').read_text().splitlines():
        case = json.loads(line)
        if case['split'] != 'development':
            continue
        query = parse_question(case['case_id'], case['question'])
        context = retrieval.retrieve(query)
        structured = {'passages': [p.to_dict() for p in context.passages],
                      'notes': context.context_notes,
                      'early': context.early_answer.to_dict() if context.early_answer else None}
        messages = prose.build_messages(query, prose._law_passages_for(query, None))
        fingerprint.update(json.dumps([structured, messages], ensure_ascii=False, sort_keys=True).encode())
        count += 1
    return {'imports_ms': (imported-started)*1000, 'load_ms': (loaded-imported)*1000,
            'chunk_ms': (chunked-loaded)*1000, 'retrieval_ms': (indexed-chunked)*1000,
            'prose_ms': (ready-indexed)*1000, 'ready_ms': (ready-started)*1000,
            'startup_peak_rss_bytes': startup_rss,
            'audit_peak_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * rss_scale,
            'context_sha256': fingerprint.hexdigest(), 'development_cases': count}


def compare(baseline, runs):
    sys.path.insert(0, str(ROOT))
    from scripts.submission_rules import SUBMISSION_FILES

    baseline = subprocess.check_output(['git', 'rev-parse', '--verify', baseline + '^{commit}'],
                                       cwd=ROOT, text=True).strip()
    extra = ('docs/materials/knowledge-base.zip', 'eval/cases.jsonl')
    histories = {'baseline': [], 'candidate': []}
    manifests = {}
    with tempfile.TemporaryDirectory(prefix='psb-search-startup-') as temporary:
        roots = {name: Path(temporary) / name for name in histories}
        for name, folder in roots.items():
            manifests[name] = {}
            for relative in tuple(SUBMISSION_FILES) + extra:
                content = (subprocess.check_output(['git', 'show', baseline + ':' + relative], cwd=ROOT)
                           if name == 'baseline' else (ROOT / relative).read_bytes())
                target = folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                manifests[name][relative] = hashlib.sha256(content).hexdigest()
        for index in range(runs):
            for name in (('baseline', 'candidate') if index % 2 == 0 else ('candidate', 'baseline')):
                started = time.perf_counter()
                result = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve()),
                                         '--worker', str(roots[name])], cwd=roots[name],
                                        text=True, capture_output=True, check=True, timeout=30)
                row = json.loads(result.stdout)
                row.update(pair=index + 1, process_ms=(time.perf_counter()-started)*1000)
                histories[name].append(row)
    fields = ('ready_ms', 'retrieval_ms', 'prose_ms', 'process_ms', 'startup_peak_rss_bytes', 'audit_peak_rss_bytes')
    summary = {name: {field: statistics.median(row[field] for row in rows) for field in fields}
               for name, rows in histories.items()}
    hashes = {r['context_sha256'] for rows in histories.values() for r in rows}
    same = len(hashes) == 1 and all(r['development_cases'] == 36 for rows in histories.values() for r in rows)
    gain = 1 - summary['candidate']['ready_ms'] / summary['baseline']['ready_ms']
    return {'task': 'D5-B2', 'baseline_commit': baseline, 'runs_per_variant': runs,
            'python': sys.version.split()[0], 'machine': platform.machine(), 'system': platform.system(),
            'cold_definition': 'Fresh interpreter and rebuilt in-memory indices per run; OS page caches not flushed.',
            'scope': 'Offline initialization and identical development contexts, not network or LLM quality.',
            'model_called': False, 'reserve_opened': False, 'same_contexts': same,
            'ready_gain_fraction': gain, 'summary': summary, 'runs': histories,
            'source_sha256': manifests, 'benchmark_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'decision': 'keep_optimization' if same and gain > .05 else 'keep_baseline'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline')
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/d5-b2/search-performance-d5.json')
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.worker)))
        return 0
    if not args.baseline or not 3 <= args.runs <= 10:
        parser.error('Укажите --baseline COMMIT и --runs от 3 до 10')
    report = compare(args.baseline, args.runs)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('same_contexts', 'ready_gain_fraction', 'summary', 'decision')}, indent=2))
    return 0 if report['same_contexts'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
