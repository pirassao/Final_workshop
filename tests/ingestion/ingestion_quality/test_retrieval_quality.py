import json
from types import SimpleNamespace

from final_workshop.ingestion.ingestion_quality import retrieval_quality as quality
from final_workshop.ingestion.ingestion_quality.qdrant_quality import operational_check, test_store as create_test_store
from final_workshop.ingestion.indexing.qdrant import IndexingError


def test_score_uses_rank_and_full_k_and_deduplicates():
    result = quality.score(['a', 'b'], ['z', 'b', 'b', 'a'])
    assert result == {'hit_at_5': 1.0, 'recall_at_5': 1.0, 'mrr_at_5': .5, 'precision_at_5': .4}
    assert quality.score(['a'], ['z'])['hit_at_5'] == 0


def test_missing_index_and_missing_reference_are_not_false_negatives(tmp_path, monkeypatch):
    path = tmp_path / 'questions.json'
    path.write_text(json.dumps({'questions': [{'id': 'x', 'question': 'q', 'source': 'pdf', 'category': 'native',
                                              'references': [{'path': 'missing', 'page': 1, 'contains': 'fact'}]}]}))
    monkeypatch.setattr(quality, 'QUESTIONS', path)
    assert quality.evaluate(None, {})['questions'][0]['status'] == 'not_run'
    indexer = SimpleNamespace(embedding_client=SimpleNamespace(), store=SimpleNamespace(), batch_size=32)
    assert quality.evaluate(indexer, {})['questions'][0]['reason'].startswith('Chunk di riferimento')


def test_operational_backend_local_is_not_contacted(tmp_path):
    config = tmp_path / '.env'
    config.write_text('RAG_INDEX_BACKEND=local\n')
    assert operational_check(config, None)['status'] == 'not_configured'


def test_test_server_rejects_operational_loopback_alias(tmp_path, monkeypatch):
    monkeypatch.delenv('QDRANT_TEST_URL', raising=False)
    config = tmp_path / '.env'
    config.write_text('QDRANT_URL=http://localhost:6333\nQDRANT_TEST_URL=http://127.0.0.1:6333\n'
                      'QDRANT_COLLECTION=docs\nQDRANT_TIMEOUT_SECONDS=1\nINDEXING_BATCH_SIZE=2\n')
    try:
        create_test_store(config, SimpleNamespace(dimensions=4, model='x', base_url='x'))
    except IndexingError as exc:
        assert 'separato' in str(exc)
    else:
        raise AssertionError('Endpoint operativo accettato')


def test_retrieval_measures_ranking_and_preserves_review_metadata(tmp_path, monkeypatch):
    path = tmp_path / 'questions.json'
    path.write_text(json.dumps({'questions': [{'id': 'review', 'question': 'q', 'source': 'prepared',
                                              'category': 'review', 'chunk_ids': ['quality-chunk-8'],
                                              'review_required': True}]}))
    monkeypatch.setattr(quality, 'QUESTIONS', path)
    chunks = quality.sample_chunks()
    class Store:
        def ensure_collection(self): pass
        def replace_document(self, document, points): self.points = points
        def search(self, vector, ids, limit):
            ordered = sorted(self.points, key=lambda p: p['payload']['chunk_id'] != 'quality-chunk-8')
            return [{**p, 'score': 0.9} for p in ordered[:limit]]
    class Embedding:
        def embed(self, texts): return [[1., 0.] for _ in texts]
    indexer = SimpleNamespace(embedding_client=Embedding(), store=Store(), batch_size=32)
    result = quality.evaluate(indexer, {})
    item = result['questions'][0]
    assert result['prepared_indexing'] == 'passed'
    assert item['status'] == 'measured'
    assert item['metrics']['mrr_at_5'] == 1
    assert item['uncertainty_preserved'] is True
    assert item['returned'][0]['reason_codes'] == ('table_structure_unverified',)
