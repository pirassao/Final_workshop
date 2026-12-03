import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from final_workshop.clients.embeddings import EmbeddingRequestError
from final_workshop.ingestion.indexing.qdrant import IndexingError, QdrantConfig
from final_workshop.ingestion.indexing.service import DocumentIndexer
from final_workshop.ingestion.uploads import UploadIngestion

ROOT = Path(__file__).resolve().parents[3]


class FakeEmbedding:
    def __init__(self):
        self.config = SimpleNamespace(base_url='https://openrouter.ai/api/v1', model='baai/bge-m3', dimensions=3)
        self.fail = False
    def embed(self, texts):
        if self.fail:
            raise EmbeddingRequestError('failure')
        return [[float(i + 1), 0.5, 0.25] for i, _ in enumerate(texts)]


class FakeStore:
    collection = 'test_collection'
    def __init__(self):
        self.documents = {}
        self.fail = False
    def ensure_collection(self):
        if self.fail: raise IndexingError('Qdrant unavailable')
    def replace_document(self, document_id, points):
        self.documents[document_id] = points


def make_pdf(path):
    doc = pymupdf.open(); page = doc.new_page()
    page.insert_text((72, 72), 'The Directorate maintains the communal pipes.')
    doc.save(path); doc.close()


def test_ingest_index_duplicate_and_reprocess(tmp_path):
    pdf = tmp_path / 'simple.pdf'; make_pdf(pdf)
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    embedding, store = FakeEmbedding(), FakeStore()
    indexer = DocumentIndexer(ingestion, embedding, store)
    record = indexer.ingest_and_index(pdf)
    assert record['index_status'] == 'indexed'
    assert indexer.is_indexed_for_current_configuration(record)
    assert not indexer.is_indexed_for_current_configuration({**record, 'index_collection': 'other'})
    points = store.documents[record['document_id']]
    assert len(points) == record['indexed_chunk_count'] > 0
    assert points[0]['payload']['pages'] == [1]
    assert points[0]['payload']['document_id'] == record['document_id']
    ids = [p['id'] for p in points]
    duplicate = ingestion.ingest_document(pdf)
    assert duplicate['duplicate'] and duplicate['index_status'] == 'indexed'
    updated = ingestion.reprocess_document(record['document_id'])
    assert updated['index_status'] == 'stale'
    assert not indexer.is_indexed_for_current_configuration(updated)
    reindexed = indexer.index_document(record['document_id'])
    assert reindexed['index_status'] == 'indexed'
    assert [p['id'] for p in store.documents[record['document_id']]] == ids


def test_preserves_conflicts_and_uncertainty(tmp_path):
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    indexer = DocumentIndexer(ingestion, FakeEmbedding(), FakeStore())
    record = indexer.ingest_and_index(ROOT / 'StdForQuality_RAG/documents/native_tables/08_tabella_lunga_multipagina.pdf')
    points = indexer.store.documents[record['document_id']]
    affected = next(p['payload'] for p in points if p['payload'].get('conflicts'))
    assert affected['usage_status'] == 'review_required'
    assert affected['reason_codes'] and affected['warnings'] and affected['pages']
    assert affected['conflicts'][0]['line_value'] != affected['conflicts'][0]['text_value']


def test_embedding_or_store_failure_not_indexed(tmp_path):
    pdf = tmp_path / 'simple.pdf'; make_pdf(pdf)
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    record = ingestion.ingest_document(pdf)
    embedding, store = FakeEmbedding(), FakeStore()
    indexer = DocumentIndexer(ingestion, embedding, store)
    for component in (embedding, store):
        component.fail = True
        with pytest.raises(IndexingError): indexer.index_document(record['document_id'])
        saved = ingestion._read()['documents'][0]
        assert saved['index_status'] == 'failed' and saved['indexed_chunk_count'] == 0
        component.fail = False
    assert indexer.index_document(record['document_id'])['index_status'] == 'indexed'


def test_embedding_spaces_have_separate_collections():
    config = QdrantConfig('http://127.0.0.1:6333', 'docs', 10)
    a = SimpleNamespace(base_url='https://openrouter.ai/api/v1', model='baai/bge-m3', dimensions=1024)
    b = SimpleNamespace(base_url='http://127.0.0.1:8000/v1', model='BAAI/bge-m3', dimensions=1024)
    assert config.collection_for(a) != config.collection_for(b)
    assert config.collection_for(a) == config.collection_for(a)


def test_remove_from_local_index_preserves_pdf_and_can_reindex(tmp_path):
    from final_workshop.ingestion.indexing.local import LocalVectorStore
    pdf = tmp_path / 'simple.pdf'; make_pdf(pdf)
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    store = LocalVectorStore(tmp_path / 'vectors.sqlite3', 'docs', 3)
    indexer = DocumentIndexer(ingestion, FakeEmbedding(), store)
    record = indexer.ingest_and_index(pdf)
    document_id = record['document_id']
    assert store.search([1, 0, 0], [document_id], 5)
    result = indexer.remove_from_index(document_id)
    assert result['index_status'] == 'not_indexed'
    assert not store.search([1, 0, 0], [document_id], 5)
    assert (ingestion.storage / record['original_path']).exists()
    assert indexer.list_documents()[0]['document_id'] == document_id
    assert indexer.ingest_and_index(pdf)['index_status'] == 'indexed'
    assert store.search([1, 0, 0], [document_id], 5)


def test_remove_failure_disables_search_and_can_retry(tmp_path):
    pdf = tmp_path / 'simple.pdf'; make_pdf(pdf)
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    store = FakeStore()
    indexer = DocumentIndexer(ingestion, FakeEmbedding(), store)
    record = indexer.ingest_and_index(pdf)
    def fail(_): raise RuntimeError('unavailable')
    store.delete_document = fail
    with pytest.raises(IndexingError): indexer.remove_from_index(record['document_id'])
    saved = ingestion._read()['documents'][0]
    assert saved['index_status'] == 'delete_failed'
    assert not indexer.is_indexed_for_current_configuration(saved)
    store.delete_document = lambda doc_id: store.documents.pop(doc_id, None)
    assert indexer.remove_from_index(record['document_id'])['index_status'] == 'not_indexed'
