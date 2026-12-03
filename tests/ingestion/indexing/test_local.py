from types import SimpleNamespace

import pymupdf

from final_workshop.ingestion.indexing.local import LocalVectorStore
from final_workshop.ingestion.indexing.service import DocumentIndexer
from final_workshop.ingestion.uploads import UploadIngestion
from final_workshop.retrieval.policy import QdrantPolicyRetriever
from final_workshop.retrieval.search import DocumentSearch


class FakeEmbedding:
    config = SimpleNamespace(base_url='http://example.test', model='test', dimensions=2)

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


def test_pdf_is_indexed_and_retrieved_with_persistent_local_store(tmp_path):
    pdf_path = tmp_path / 'document.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), 'The council maintains the communal pipes.')
        pdf.save(pdf_path)
    storage = tmp_path / 'uploads'
    store = LocalVectorStore(storage / 'vectors.sqlite3', 'test', 2)
    indexer = DocumentIndexer(UploadIngestion(storage), FakeEmbedding(), store)
    record = indexer.ingest_and_index(pdf_path)
    assert record['index_status'] == 'indexed'
    fresh_store = LocalVectorStore(storage / 'vectors.sqlite3', 'test', 2)
    fresh_indexer = DocumentIndexer(UploadIngestion(storage), FakeEmbedding(), fresh_store)
    results = QdrantPolicyRetriever(DocumentSearch(fresh_indexer)).search('Who maintains the pipes?')
    assert results and results[0].document_id == record['document_id']
    assert 'communal pipes' in results[0].text
    assert results[0].pages == (1,)
    assert fresh_indexer.ingest_and_index(pdf_path)['duplicate'] is True


def test_replace_is_atomic_and_collections_are_isolated(tmp_path):
    path = tmp_path / 'vectors.sqlite3'
    store = LocalVectorStore(path, 'one', 2)
    store.ensure_collection()
    good = {'id': '1', 'vector': [1, 0], 'payload': {'document_id': 'doc', 'text': 'original'}}
    store.replace_document('doc', [good])
    import pytest
    with pytest.raises(Exception):
        store.replace_document('doc', [{**good, 'vector': [1]}])
    assert store.search([1, 0], ['doc'], 5)[0]['payload']['text'] == 'original'
    assert LocalVectorStore(path, 'two', 2).search([1, 0], ['doc'], 5) == []
