"""Frozen long-law evidence benchmark; no real model or legal-quality score."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def evaluate():
    from legal_chunks import chunk_documents
    from legal_contracts import Query
    from legal_engine import RetrievalEngine
    from legal_loader import load_corpus
    from scripts.evaluate_routing import covered

    class Capture:
        def complete(self, messages, **kwargs):
            self.payload = json.loads(messages[1]['content'])
            raise RuntimeError('Evidence capture only')

    corpus = load_corpus(ROOT / 'docs/materials')
    docs = {d.document_id: d for d in corpus.documents}
    client = Capture()
    engine = RetrievalEngine(corpus.documents, chunk_documents(corpus.documents), client)
    dataset = ROOT / 'eval/long-context-cases.jsonl'
    rows = []
    for line in dataset.read_text().splitlines():
        case = json.loads(line)
        for e in case['evidence']:
            assert docs[e['document_id']].text[e['start_char']:e['end_char']] == e['quote']
        client.payload = {}
        engine.answer(Query('independent-long-law', case['question']))
        context = client.payload.get('context', [])
        notes = client.payload.get('structural_context', {})
        missing = [i for i, e in enumerate(case['evidence']) if not covered(e, context)]
        body_gap = case['missing_clause']
        recognized = not body_gap or any(
            item['document_id'] == body_gap['document_id'] and item['number'] == body_gap['number']
            for item in notes.get('missing_clause_bodies', []))
        rows.append({'case_id': case['case_id'], 'passed': not missing and recognized,
                     'evidence_total': len(case['evidence']), 'evidence_missing': missing,
                     'missing_body_recognized': bool(recognized),
                     'context_characters': sum(len(p['text']) for p in context),
                     'incomplete_units': len(notes.get('incomplete_units', []))})
    return {'scope': 'Known source-span completeness only, not LLM judge quality',
            'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'dataset_sha256': hashlib.sha256(dataset.read_bytes()).hexdigest(),
            'runtime_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted(ROOT.glob('legal_*.py'))},
            'passed': sum(r['passed'] for r in rows), 'total': len(rows),
            'evidence_covered': sum(r['evidence_total'] - len(r['evidence_missing']) for r in rows),
            'evidence_total': sum(r['evidence_total'] for r in rows),
            'mean_context_characters': round(sum(r['context_characters'] for r in rows) / len(rows)),
            'max_context_characters': max(r['context_characters'] for r in rows), 'cases': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = evaluate()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k not in {'cases', 'runtime_sha256'}}, ensure_ascii=False))


if __name__ == '__main__':
    main()
