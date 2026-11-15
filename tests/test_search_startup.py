"""Search metadata reuse must preserve the original unsplit BM25 token stream."""

from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_loader import load_corpus
from legal_search import SearchIndex, tokenize

ROOT = Path(__file__).resolve().parents[1]


class SearchStartupTests(unittest.TestCase):
    def test_corpus_postings_match_full_original_fields(self):
        corpus = load_corpus(ROOT / 'docs/materials')
        passages = chunk_documents(corpus.documents)
        documents = {d.document_id: d for d in corpus.documents}
        index = SearchIndex(corpus.documents, passages)
        actual = defaultdict(Counter)
        for term, postings in index._postings.items():
            for pid, frequency in postings:
                actual[pid][term] = frequency
        for p in passages:
            d = documents[p.document_id]
            expected = Counter(tokenize(' '.join((d.title, d.source_name, p.locator or '', p.text))))
            self.assertEqual(actual[p.passage_id], expected)
            self.assertEqual(index._lengths[p.passage_id], sum(expected.values()))

    def test_new_index_does_not_reuse_changed_source_identity(self):
        corpus = load_corpus(ROOT / 'docs/materials')
        original = next(d for d in corpus.documents if 'П-17-2024' in d.source_name)
        passages = chunk_documents((original,))
        before = SearchIndex((original,), passages)
        changed = replace(original, title='Договор К-99/2026', source_name='К-99-2026.txt')
        after = SearchIndex((changed,), passages)
        self.assertTrue(before.search('П-17/2024')[0].exact_document_number)
        self.assertTrue(after.search('К-99/2026')[0].exact_document_number)
        self.assertFalse(any(h.exact_document_number for h in after.search('П-17/2024')))
        self.assertNotEqual(before.cache_namespace, after.cache_namespace)


if __name__ == '__main__':
    unittest.main()
