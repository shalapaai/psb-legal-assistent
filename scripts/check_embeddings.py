"""D3-B2 transport/reuse experiment; synthetic by default, no quality claims."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def experiment(*, live=False):
    import httpx
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import ConfigurationError, Settings, _first
    from legal_loader import load_corpus
    from legal_observability import corpus_fingerprint
    from legal_search import EmbeddingSearchIndex

    corpus = load_corpus(ROOT / 'docs/materials')
    passages = chunk_documents(corpus.documents)
    request_sizes, character_sizes = [], []

    def synthetic(request):
        texts = json.loads(request.content)['input']
        request_sizes.append(len(texts))
        character_sizes.append(sum(map(len, texts)))
        # Hash coordinates deliberately have no semantic meaning. Reverse index
        # order to exercise the real client's restoration of provider ordering.
        data = [{'index': i, 'embedding': [v + 1 for v in hashlib.sha256(text.encode()).digest()[:8]]}
                for i, text in enumerate(texts)]
        return httpx.Response(200, json={'data': data[::-1]})

    settings = Settings('http://synthetic.invalid/v1', 'synthetic-contract-only', 'fixture',
                        embedding_model='fixture-embedding', max_retries=0)
    with ProxyClient(settings, transport=httpx.MockTransport(synthetic)) as client:
        index = EmbeddingSearchIndex(corpus.documents, passages, client)
        build_requests = len(request_sizes)
        expected = tuple(p.passage_id for p in passages)
        if index.embeddings.status != 'ready' or index.embeddings.passage_ids != expected:
            raise RuntimeError('Synthetic index contract failed')
        index.search('Срок оплаты договора')
        index.search('Условия поставки товара')
        if request_sizes[build_requests:] != [1, 1]:
            raise RuntimeError('Corpus was re-embedded during queries')
        if any(index.passage(p.passage_id) != p for p in passages):
            raise RuntimeError('Source identity changed')
    report = {'task': 'D3-B2', 'corpus_sha256': corpus_fingerprint(corpus),
        'documents': len(corpus.documents), 'passages': len(passages),
        'production_mode': 'bm25', 'decision': 'keep_baseline_until_D3_B3_measures_live_gain',
        'contract': {'status': 'passed', 'mode': 'synthetic_mock_transport',
            'manifest_sha256': index.embeddings.manifest_sha256,
            'dimensions': index.embeddings.dimension, 'build_requests': build_requests,
            'query_requests': len(request_sizes) - build_requests,
            'max_batch_size': max(request_sizes[:build_requests]),
            'max_batch_characters': max(character_sizes[:build_requests]),
            'corpus_reembedded_per_query': False, 'all_original_passage_ids_preserved': True,
            'semantic_quality_evaluated': False},
        'live': {'status': 'not_run', 'request_attempted': False,
                 'embedding_model_id_configured': bool(_first(os.environ, 'EMB_MODEL'))},
        'legal_quality_evaluated': False, 'platform_submission_made': False}
    try:
        real_settings = Settings.from_env()
    except ConfigurationError:
        report['live']['status'] = 'blocked_missing_or_invalid_proxy_configuration'
        return report
    if not real_settings.embedding_model:
        report['live']['status'] = 'blocked_missing_embedding_model_id'
        return report
    if live:
        with ProxyClient(real_settings) as client:
            actual = EmbeddingSearchIndex(corpus.documents, passages, client)
            report['live'].update(status=actual.embeddings.status,
                request_attempted=actual.embeddings.build_requests > 0,
                build_requests=actual.embeddings.build_requests,
                dimensions=actual.embeddings.dimension)
            if actual.embeddings.status == 'ready':
                hits = actual.embeddings.search('Срок оплаты договора')
                report['live']['query_contract_verified'] = hits is not None
                if hits is None:
                    report['live']['status'] = 'query_failed_bm25_kept'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Use explicitly configured organiser embeddings proxy')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    report = experiment(live=args.live)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.live:
        if report['live']['status'].startswith('blocked'):
            return 2
        return int(report['live']['status'] != 'ready')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
