"""Reproducible diagnostic baseline on public corpus, without demo answers."""

import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


CASES = (
    ('П-17/2024', 'Договор поставки П-17-2024', ''),
    ('ПТ-05/2023', 'Договор поставки ПТ-05-2023', ''),
    ('беспрепятственный доступ транспорта', 'Договор аренды', '4.3.'),
    ('П-17/2024 6.1 приемка по качеству', 'Договор поставки П-17-2024', '6.1.'),
    ('ПТ-05/2023 предоплата', 'Договор поставки ПТ-05-2023', '4.2.'),
    ('оригиналы договоров три рабочих дня', 'Служебная записка', 'трёх'),
    ('Какой максимальный срок испытания можно установить главному бухгалтеру?',
     'ТК_ст70', 'шести месяцев'),
    ('П-17/2024 приемка качество', 'Договор поставки П-17-2024', '6.1.'),
)


def main():
    from legal_chunks import chunk_documents
    from legal_loader import load_corpus
    from legal_search import SearchIndex

    start = time.perf_counter()
    corpus = load_corpus(ROOT / 'docs/materials')
    passages = chunk_documents(corpus.documents)
    index = SearchIndex(corpus.documents, passages)
    build_ms = (time.perf_counter() - start) * 1000
    results = []
    start = time.perf_counter()
    for query, name, quote in CASES:
        hits = index.search(query, top_k=5)
        rank = next((i for i, hit in enumerate(hits, 1)
                     if name in index.document(hit.document_id).source_name
                     and quote.casefold() in index.passage(hit.passage_id).text.casefold()), None)
        results.append({'query': query, 'expected_source_contains': name,
                        'expected_text_contains': quote, 'rank_at_5': rank,
                        'hits': [h.to_dict() for h in hits]})
    report = {
        'task': 'D1-B3', 'scope': 'Public corpus diagnostic, not hidden benchmark or legal quality',
        'documents': len(corpus.documents), 'passages': len(passages), 'top_k': 5,
        'recall_at_5': sum(r['rank_at_5'] is not None for r in results) / len(results),
        'mrr_at_5': sum(1 / r['rank_at_5'] if r['rank_at_5'] else 0 for r in results) / len(results),
        'build_ms': round(build_ms, 3),
        'queries_total_ms': round((time.perf_counter() - start) * 1000, 3), 'cases': results,
    }
    output = ROOT / 'eval/retrieval-baseline.json'
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k != 'cases'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
