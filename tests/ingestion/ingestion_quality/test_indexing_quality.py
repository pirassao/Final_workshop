import unittest
from types import SimpleNamespace

import tiktoken

from final_workshop.ingestion.ingestion_quality.indexing_quality import run_check, sample_chunks
from final_workshop.ingestion.indexing.qdrant import IndexingError


class FakeClient:
    config = SimpleNamespace(model='modello-di-prova', dimensions=3)
    def __init__(self): self.calls = 0
    def embed(self, texts):
        self.calls += 1
        return [[1.0, 0.0, 0.0] for _ in texts]


class FakeStore:
    collection = 'quality_test_123'; dimensions = 3; _base = '/collections/quality_test_123'
    def __init__(self, fail_insert=False, fail_cleanup=False):
        self.exists = False; self.points = []; self.fail_insert = fail_insert; self.fail_cleanup = fail_cleanup
    def _request(self, method, path, body=None, *, allow_missing=False):
        if method == 'GET': return {'present': True} if self.exists else None
        if method == 'PUT': self.exists = True; return True
        if method == 'DELETE':
            if self.fail_cleanup: raise IndexingError('non disponibile')
            self.exists = False; self.points = []; return True
        if method == 'POST': return {'points': self.points, 'next_page_offset': None}
        raise AssertionError(method)
    def ensure_collection(self): assert self.exists
    def replace_document(self, document_id, points):
        if self.fail_insert: raise IndexingError('inserimento fallito')
        self.points = list(points)


def run(client, store, **kwargs):
    return run_check(client, store, sample_chunks(), encoding=tiktoken.get_encoding('cl100k_base'),
                     max_chunk_tokens=kwargs.get('max_chunk_tokens', 512),
                     max_total_tokens=kwargs.get('max_total_tokens', 4000), batch_size=32)


class QualityTest(unittest.TestCase):
    def test_success_and_cleanup(self):
        store, client = FakeStore(), FakeClient()
        report = run(client, store)
        self.assertEqual(report['indexing']['status'], 'passed')
        self.assertEqual(report['indexing']['saved'], 8)
        self.assertEqual(report['indexing']['after_replacement'], 7)
        self.assertEqual(report['cleanup']['status'], 'passed')
        self.assertFalse(store.exists)
        self.assertEqual(client.calls, 1)

    def test_insert_failure_cleans_collection(self):
        store = FakeStore(fail_insert=True)
        report = run(FakeClient(), store)
        self.assertEqual(report['indexing']['status'], 'failed')
        self.assertEqual(report['cleanup']['status'], 'passed')
        self.assertFalse(store.exists)

    def test_cleanup_failure_is_reported(self):
        store = FakeStore(fail_cleanup=True)
        report = run(FakeClient(), store)
        self.assertEqual(report['cleanup']['status'], 'unverified')
        self.assertEqual(report['cleanup']['collection'], store.collection)

    def test_budget_prevents_calls(self):
        client, store = FakeClient(), FakeStore()
        report = run(client, store, max_total_tokens=1)
        self.assertEqual(client.calls, 0)
        self.assertEqual(report['embedding']['status'], 'not_run')
        self.assertFalse(store.exists)

    def test_oversized_chunks_rejected(self):
        client, store = FakeClient(), FakeStore()
        report = run(client, store, max_chunk_tokens=2)
        self.assertTrue(report['rejected'])
        self.assertLess(report['eligible'], 8)

    def test_embedding_connection_failure_does_not_create_collection(self):
        from final_workshop.clients.embeddings import EmbeddingRequestError
        class OfflineClient(FakeClient):
            def embed(self, texts): raise EmbeddingRequestError('Servizio embedding non raggiungibile.')
        store = FakeStore()
        report = run(OfflineClient(), store)
        self.assertEqual(report['embedding']['status'], 'failed')
        self.assertIn('non raggiungibile', report['errors'][0])
        self.assertFalse(store.exists)

    def test_wrong_embedding_dimension_fails(self):
        class BadClient(FakeClient):
            def embed(self, texts): return [[1.0] for _ in texts]
        store = FakeStore()
        report = run(BadClient(), store)
        self.assertEqual(report['embedding']['status'], 'failed')
        self.assertFalse(store.exists)

    def test_existing_collection_never_deleted(self):
        store = FakeStore(); store.exists = True
        report = run(FakeClient(), store)
        self.assertEqual(report['indexing']['status'], 'failed')
        self.assertEqual(report['cleanup']['status'], 'not_needed')
        self.assertTrue(store.exists)


if __name__ == '__main__': unittest.main()
