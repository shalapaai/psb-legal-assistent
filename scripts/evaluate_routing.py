"""Frozen retrieval-only audit. No model calls, ZIP builds or runtime labels."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))




class Capture:
    def __init__(self):
        self.context = ()

    def complete(self, messages, **kwargs):
        self.context = json.loads(messages[1]['content'])['context']
        raise RuntimeError('Audit intentionally stops before generation')


def covered(evidence, context):
    cursor = evidence['start_char']
    for passage in sorted((p for p in context if p['document_id'] == evidence['document_id']),
                          key=lambda p: p['start']):
        if passage['start'] <= cursor:
            cursor = max(cursor, passage['end'])
    return cursor >= evidence['end_char']


def evaluate():
    from legal_batch import _query
    from legal_chunks import chunk_documents
    from legal_contracts import Message, MessageRole, Query
    from legal_engine import RetrievalEngine
    from legal_loader import load_corpus

    corpus = load_corpus(ROOT / 'docs/materials')
    documents = {d.document_id: d for d in corpus.documents}
    capture = Capture()
    engine = RetrievalEngine(corpus.documents, chunk_documents(corpus.documents), capture)
    groups = {}
    hashes = {}
    for filename in ('cases.jsonl', 'routing-cases.jsonl'):
        path = ROOT / 'eval' / filename
        hashes[filename] = hashlib.sha256(path.read_bytes()).hexdigest()
        rows = []
        for line in path.read_text().splitlines():
            case = json.loads(line)
            routing = filename == 'routing-cases.jsonl'
            if not routing and set(case['expected']['allowed_statuses']) <= {
                    'clarification', 'refused_illegal', 'out_of_scope'}:
                continue
            evidence = [e for e in case['evidence'] if e['role'] == 'grounding']
            for item in evidence:
                assert documents[item['document_id']].text[item['start_char']:item['end_char']] == item['quote']
            if routing:
                query = Query('independent-audit', case['question'], history=tuple(
                    Message(MessageRole(m['role']), m['content']) for m in case['history']),
                    document_ids=tuple(case['document_ids']))
            else:
                query = _query('independent-audit', case['question'])
            capture.context = ()
            result = engine.answer(query)
            selected = {p['document_id'] for p in capture.context}
            missing = [i for i, item in enumerate(evidence) if not covered(item, capture.context)]
            forbidden = sorted(selected & set(case.get('forbidden_document_ids', [])))
            early = case.get('expected_early_status')
            passed = result.status.value == early if early else not missing and bool(capture.context)
            rows.append({'case_id': case['case_id'], 'passed': passed and not forbidden,
                         'evidence_total': len(evidence), 'evidence_missing': missing,
                         'forbidden_documents': forbidden,
                         'context_characters': sum(len(p['text']) for p in capture.context),
                         'context_documents': sorted(selected),
                         'early_status': result.status.value if not capture.context else None})
        groups[filename] = {'passed': sum(row['passed'] for row in rows), 'total': len(rows),
                            'evidence_covered': sum(r['evidence_total'] - len(r['evidence_missing']) for r in rows),
                            'evidence_total': sum(r['evidence_total'] for r in rows),
                            'forbidden_cases': sum(bool(r['forbidden_documents']) for r in rows),
                            'mean_context_characters': round(sum(r['context_characters'] for r in rows) / len(rows)),
                            'cases': rows}
    runtime = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(ROOT.glob('legal_*.py'))}
    return {'scope': 'Evidence coverage and routing only; not LLM judge quality',
            'base_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'dataset_sha256': hashes, 'runtime_sha256': runtime, 'groups': groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = evaluate()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({name: {k: v for k, v in data.items() if k != 'cases'}
                      for name, data in report['groups'].items()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
