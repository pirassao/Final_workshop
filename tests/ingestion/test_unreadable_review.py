import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
from fastapi import FastAPI
from fastapi.testclient import TestClient

from final_workshop.endpoints.upload import router
from final_workshop.ingestion.indexing.service import DocumentIndexer
from final_workshop.ingestion.uploads import UploadIngestion
from final_workshop.retrieval.policy import QdrantPolicyRetriever

ROOT = Path(__file__).resolve().parents[2]


def test_unreadable_area_decisions_and_manual_retrieval(tmp_path):
    pdf = pymupdf.open()
    pdf.new_page()
    path = tmp_path / 'unreadable.pdf'
    pdf.save(path)
    pdf.close()
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    record = ingestion.ingest_document(path)
    assert record['status'] == 'needs_review'
    embedding = Mock()
    embedding.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    store = Mock(collection='test')
    indexer = DocumentIndexer(ingestion, embedding, store)
    initial = indexer.index_document(record['document_id'])
    assert initial['index_status'] == 'not_indexed'
    app = FastAPI()
    app.include_router(router)
    app.state.document_indexer = SimpleNamespace(_indexer=lambda: indexer)
    url = f"/documents/{record['document_id']}"
    with TestClient(app) as client:
        areas = client.get(url + '/regions').json()['regions']
        assert len(areas) == 1 and areas[0]['reason'] == 'no_usable_text'
        region = areas[0]['region_id']
        assert client.get(url + f'/pages/1/preview?region_id={region}').status_code == 200
        original_page = client.get(url + '/pages/1/preview')
        highlighted = client.get(url + f'/pages/1/preview?region_id={region}&highlight=true')
        assert highlighted.status_code == 200 and highlighted.content != original_page.content
        assert client.get(url + '/pages/1/preview').content == original_page.content
        decision_url = url + '/regions/' + region
        assert client.post(decision_url, json={'decision': 'needed'}).status_code == 400
        response = client.post(decision_url, json={'decision': 'needed', 'description': 'Opening times',
                                                    'transcription': 'Monday: 9:00', 'notes': 'Check Tuesday'})
        assert response.status_code == 200 and response.json()['index_status'] == 'indexed'
        points = store.replace_document.call_args.args[1]
        payload = points[0]['payload']
        assert payload['usage_status'] == 'review_required' and payload['region_id'] == region
        assert 'Operator description: Opening times' in payload['text']
        assert 'Operator transcription: Monday: 9:00' in payload['text']
        search = Mock()
        search.search.return_value = [{'payload': payload, 'score': 0.9}]
        retrieved = QdrantPolicyRetriever(search).search('opening times')
        assert retrieved[0].region_id == region and 'operator_supplied_content' in retrieved[0].reason_codes
        assert client.get(url + '/regions').json()['regions'][0]['review']['decision'] == 'needed'
        assert client.post(decision_url, json={'decision': 'not_needed'}).status_code == 200
        assert store.replace_document.call_args.args[1] == []
        assert client.get(url + '/regions').json()['regions'][0]['review']['decision'] == 'not_needed'
        assert client.post(url + '/regions/not-a-region', json={'decision': 'not_needed'}).status_code == 400
    saved = json.loads((ingestion.storage / 'results' / record['document_id'] / 'reviews.json').read_text())
    assert saved['sha256'] == record['sha256']
    assert ingestion.reprocess_document(record['document_id'])['status'] == 'needs_review'
    with TestClient(app) as client:
        assert client.get(url + '/regions').json()['regions'][0]['review']['decision'] == 'not_needed'


def test_ocr_failure_creates_reviewable_image_area(tmp_path, monkeypatch):
    from final_workshop.ingestion.extraction import uploads

    class BrokenOCR:
        def __init__(self, *args):
            pass

        def recognize(self, image):
            raise RuntimeError('unreadable')

        def close(self):
            pass

    monkeypatch.setattr(uploads, 'model_manifest', lambda *args: {})
    monkeypatch.setattr(uploads, 'RapidOcrBackend', BrokenOCR)
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    record = ingestion.ingest_document(ROOT / 'StdForQuality_RAG/documents/scanner_text/01_testo_semplice.pdf')
    assert record['status'] == 'needs_review'
    from final_workshop.ingestion.reviews import regions_for
    areas = regions_for(ingestion, record)
    assert areas and all(area['reason'] == 'ocr_failed' for area in areas)
    assert all(area['bbox'][2] > area['bbox'][0] and area['bbox'][3] > area['bbox'][1] for area in areas)


def test_too_many_unreadable_areas_rejects_without_storing_or_indexing(tmp_path, monkeypatch):
    monkeypatch.delenv('MAX_UNREADABLE_REGIONS', raising=False)
    pdf = pymupdf.open()
    for _ in range(4):
        pdf.new_page()
    path = tmp_path / 'three-blank-pages.pdf'
    pdf.save(path)
    pdf.close()
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    embedding, store = Mock(), Mock(collection='test')
    indexer = DocumentIndexer(ingestion, embedding, store)
    app = FastAPI()
    app.include_router(router)
    app.state.document_indexer = indexer
    with TestClient(app) as client:
        response = client.post('/documents', files={'file': ('many.pdf', path.read_bytes(), 'application/pdf')})
    assert response.status_code == 422
    assert 'too many areas' in response.json()['detail']
    assert '4; maximum 3' in response.json()['detail']
    assert ingestion._read()['documents'] == []
    assert not list((ingestion.storage / 'originals').glob('*.pdf'))
    assert not list((ingestion.storage / 'results').glob('doc-*'))
    embedding.embed.assert_not_called()
    store.replace_document.assert_not_called()


def test_unreadable_area_limit_is_inclusive(tmp_path, monkeypatch):
    monkeypatch.delenv('MAX_UNREADABLE_REGIONS', raising=False)
    pdf = pymupdf.open()
    pdf.new_page()
    pdf.new_page()
    pdf.new_page()
    path = tmp_path / 'two-blank-pages.pdf'
    pdf.save(path)
    pdf.close()
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    record = ingestion.ingest_document(path)
    assert record['status'] == 'needs_review'
    assert record['unreadable_region_count'] == 3
    assert len(ingestion._read()['documents']) == 1


def test_failed_index_saves_decision_and_allows_retry(tmp_path):
    pdf = pymupdf.open(); pdf.new_page()
    path = tmp_path / 'blank.pdf'; pdf.save(path); pdf.close()
    ingestion = UploadIngestion(tmp_path / 'store', root=ROOT)
    record = ingestion.ingest_document(path)
    embedding = Mock()
    embedding.embed.side_effect = RuntimeError('unavailable')
    store = Mock(collection='test')
    indexer = DocumentIndexer(ingestion, embedding, store)
    app = FastAPI(); app.include_router(router)
    app.state.document_indexer = SimpleNamespace(_indexer=lambda: indexer)
    url = f"/documents/{record['document_id']}"
    with TestClient(app) as client:
        region = client.get(url + '/regions').json()['regions'][0]['region_id']
        decision_url = url + '/regions/' + region
        body = {'decision': 'needed', 'description': 'Hours'}
        assert client.post(decision_url, json=body).status_code == 503
        assert client.get(url + '/regions').json()['regions'][0]['review']['description'] == 'Hours'
        assert ingestion._read()['documents'][0]['index_status'] == 'failed'
        embedding.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
        assert client.post(decision_url, json=body).json()['index_status'] == 'indexed'
