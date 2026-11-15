"""D5-B1: offline corpus and development evidence audit; no generation or reserve."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def covers(start, end, spans):
    cursor = start
    for first, last in sorted(spans):
        if first > cursor:
            break
        cursor = max(cursor, last)
        if cursor >= end:
            return True
    return False


def check_documents(corpus, passages, inventory):
    from legal_chunks import law_sections

    errors, rows = [], []
    documents = {d.document_id: d for d in corpus.documents}
    expected = {item['file']: item for item in inventory}
    actual = {item.file: item.to_dict() for item in corpus.inventory}
    if len(expected) != len(inventory) or len(actual) != len(corpus.inventory):
        errors.append('duplicate_inventory_name')
    if actual != expected:
        errors.append('inventory_mismatch')
    if set(expected) != {d.source_name for d in corpus.documents}:
        errors.append('document_inventory_mismatch')
    if len(documents) != len(corpus.documents):
        errors.append('duplicate_document_id')
    if len({p.passage_id for p in passages}) != len(passages):
        errors.append('duplicate_passage_id')
    by_document = defaultdict(list)
    for passage in passages:
        by_document[passage.document_id].append(passage)
        if passage.document_id not in documents:
            errors.append('unknown_document:' + passage.passage_id)
    for document in corpus.documents:
        chunks = sorted(by_document[document.document_id], key=lambda p: p.start)
        issues, cursor = [], 0
        for passage in chunks:
            try:
                passage.validate_in(document)
            except (ValueError, TypeError):
                issues.append('invalid_passage:' + passage.passage_id)
            if passage.start < cursor:
                issues.append('overlapping_passages')
            if document.text[cursor:passage.start].strip():
                issues.append('uncovered_text')
            cursor = passage.end
            for label in (passage.locator or '').split('; '):
                if not label or label == 'редакционная пометка':
                    continue
                if label.startswith('п. '):
                    number = re.escape(label[3:])
                    if not re.search(r'(?:^|\n)\s*' + number + r'[.)](?:\s|$)', passage.text):
                        issues.append('unsupported_clause_locator:' + passage.passage_id)
                elif label not in document.text:
                    issues.append('unsupported_heading_locator:' + passage.passage_id)
        if document.text[cursor:].strip():
            issues.append('uncovered_tail')
        # Geometric probes test source availability, not semantic search quality.
        visible = [m.start() for m in re.finditer(r'\S', document.text)]
        points = [visible[0], visible[len(visible) // 2], visible[-1]]
        probes = {label: any(p.start <= point < p.end for p in chunks)
                  for label, point in zip(('beginning', 'middle', 'end'), points)}
        if not all(probes.values()):
            issues.append('missing_source_probe')
        sections = law_sections(document)
        if any(not 0 <= s.start <= s.header_end <= s.intro_end <= s.end <= len(document.text)
               or (s.parent is not None and not 0 <= s.parent < len(sections)) for s in sections):
            issues.append('invalid_law_section')
        rows.append({'document_id': document.document_id, 'source_name': document.source_name,
                     'kind': document.kind.value, 'characters': len(document.text),
                     'passages': len(chunks), 'law_sections': len(sections), 'source_probes': probes,
                     'passed': not issues, 'issues': issues})
        errors.extend(document.source_name + ':' + issue for issue in issues)
    return rows, errors


def check_development(corpus, passages, dataset):
    from legal_batch import _query
    from legal_contracts import DocumentKind
    from legal_engine import RetrievalEngine
    from legal_prose import FULL_LAW_DOCUMENT_CHARS, ProseEngine
    from legal_retrieval import related_documents
    from legal_validate import instruction_markers, source_facts

    documents = {d.document_id: d for d in corpus.documents}
    registry = {p.passage_id: p for p in passages}
    retrieval = RetrievalEngine(corpus.documents, passages)
    prose = ProseEngine(corpus.documents, passages, None, retrieval=retrieval)
    errors, rows, skipped, fact_spans = [], [], [], []
    for passage in passages:
        if retrieval._index.passage(passage.passage_id) != passage:
            errors.append('index_passage_mismatch:' + passage.passage_id)
    for relation in corpus.relations:
        endpoints = {relation.source_document_id, relation.target_document_id}
        if not endpoints <= documents.keys():
            errors.append('unknown_relation_endpoint')
        elif any(not endpoints <= related_documents({did}, corpus.relations) for did in endpoints):
            errors.append('missing_related_document')
    for line in Path(dataset).read_text(encoding='utf-8').splitlines():
        case = json.loads(line)
        if case['split'] != 'development':
            continue
        if set(case['expected']['allowed_statuses']) <= {'clarification', 'refused_illegal', 'out_of_scope'}:
            skipped.append({'case_id': case['case_id'], 'reason': 'not_an_evidence_recall_target'})
            continue
        evidence = [e for e in case['evidence'] if e['role'] == 'grounding']
        fact_spans.extend(e for e in evidence if not instruction_markers(e['quote']))
        invalid = []
        for index, item in enumerate(evidence):
            doc = documents.get(item['document_id'])
            if (doc is None or doc.source_name != item['source_name']
                    or not 0 <= item['start_char'] < item['end_char'] <= len(doc.text)
                    or doc.text[item['start_char']:item['end_char']] != item['quote']):
                invalid.append(index)
        query = _query(case['case_id'], case['question'])
        selected = retrieval.retrieve(query)
        if any(registry.get(p.passage_id) != p for p in selected.passages):
            errors.append('dangling_selected_id:' + case['case_id'])
        structured = defaultdict(list)
        for p in selected.passages:
            structured[p.document_id].append((p.start, p.end))
        laws = prose._law_passages_for(query, None)
        if any(registry.get(p.passage_id) != p for p in laws):
            errors.append('dangling_prose_id:' + case['case_id'])
        _, shown = prose._law_context(laws)
        submission = defaultdict(list)
        for did, chunks in shown.items():
            if len(documents[did].text) <= FULL_LAW_DOCUMENT_CHARS:
                submission[did].append((0, len(documents[did].text)))
            else:
                submission[did].extend((p.start, p.end) for p in chunks)
        message = prose.build_messages(query, laws)[1]['content']
        for doc in corpus.documents:
            if doc.kind is DocumentKind.COMPANY:
                if doc.text.strip() not in message:
                    errors.append('company_text_missing_from_prompt:' + case['case_id'])
                submission[doc.document_id].append((0, len(doc.text)))
        missing = {name: [i for i, e in enumerate(evidence)
                          if not covers(e['start_char'], e['end_char'], spans[e['document_id']])]
                   for name, spans in (('structured', structured), ('prose', submission))}
        ok = not invalid and not any(missing.values())
        rows.append({'case_id': case['case_id'], 'evidence_total': len(evidence),
                     'invalid_source_spans': invalid, 'missing': missing, 'passed': ok})
        if not ok:
            errors.append('development_gap:' + case['case_id'])
    marked = []
    for doc in corpus.documents:
        if instruction_markers(doc.text):
            facts = source_facts(doc.text)
            chunks = [p for p in passages if p.document_id == doc.document_id]
            intact = all(p.text == doc.text[p.start:p.end] for p in chunks)
            expected_facts = [e for e in fact_spans if e['document_id'] == doc.document_id]
            usable = bool(facts.strip()) and len(facts) == len(doc.text) and all(
                facts[e['start_char']:e['end_char']] == e['quote'] for e in expected_facts)
            marked.append({'document_id': doc.document_id, 'source_name': doc.source_name,
                           'source_passages_intact': intact, 'nonempty_fact_view': usable,
                           'useful_fact_spans_checked': len(expected_facts)})
            if not intact or not usable:
                errors.append('instruction_document_lost_facts:' + doc.document_id)
    return {'cases': rows, 'excluded_cases': skipped, 'instruction_documents': marked,
            'relations_checked': len(corpus.relations)}, errors


def audit(data_dir, inventory_path, dataset):
    from legal_chunks import chunk_documents
    from legal_loader import load_corpus

    corpus = load_corpus(data_dir)
    passages = chunk_documents(corpus.documents)
    inventory = json.loads(Path(inventory_path).read_text(encoding='utf-8'))
    rows, errors = check_documents(corpus, passages, inventory)
    repeated = chunk_documents(tuple(reversed(corpus.documents)))
    if {p.passage_id: p for p in repeated} != {p.passage_id: p for p in passages}:
        errors.append('unstable_passage_ids')
    development, gaps = check_development(corpus, passages, dataset)
    errors.extend(gaps)
    counts = Counter(d.kind.value for d in corpus.documents)
    return {'task': 'D5-B1', 'scope': 'source integrity and development evidence coverage only',
            'passed': not errors, 'errors': errors, 'documents': len(rows), 'kinds': dict(counts),
            'passages': len(passages), 'stable_passage_ids': 'unstable_passage_ids' not in errors,
            'inventory_sha256': digest(inventory_path),
            'auditor_sha256': digest(__file__),
            'dataset_sha256': digest(dataset), 'model_called': False, 'reserve_opened': False,
            'legal_quality_evaluated': False, 'document_checks': rows, 'development': development,
            'runtime_sha256': {p.name: digest(p) for p in sorted(ROOT.glob('legal_*.py'))},
            'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'docs/materials')
    parser.add_argument('--inventory', type=Path, default=ROOT / 'docs/materials/corpus-inventory.json')
    parser.add_argument('--cases', type=Path, default=ROOT / 'eval/cases.jsonl')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/d5-b1/corpus-coverage-d5.json')
    args = parser.parse_args()
    report = audit(args.data_dir, args.inventory, args.cases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('passed', 'documents', 'kinds', 'passages', 'errors')}, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
