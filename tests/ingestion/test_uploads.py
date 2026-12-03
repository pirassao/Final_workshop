import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
import pytest

from final_workshop.ingestion.uploads import UploadIngestion

ROOT = Path(__file__).resolve().parents[2]


def make_pdf(path, text='The Directorate is responsible for water.'):
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()


def test_upload_duplicate_and_provenance(tmp_path):
    pdf = tmp_path / 'source.pdf'
    make_pdf(pdf)
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(pdf)
    assert result['status'] == 'completed'
    assert not result['duplicate']
    assert (service.storage / result['original_path']).read_bytes() == pdf.read_bytes()
    chunks = json.loads((service.storage / result['artifacts']['chunks']).read_text())
    assert chunks[0]['pages'] == [1]
    assert chunks[0]['document_id'] == result['document_id']
    assert 'Directorate' in chunks[0]['text']
    duplicate = service.ingest_document(pdf, 'another-name.pdf')
    assert duplicate['duplicate'] and duplicate['document_id'] == result['document_id']
    assert len(json.loads(service.manifest_path.read_text())['documents']) == 1


def test_invalid_and_empty_text(tmp_path):
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    bad = tmp_path / 'bad.pdf'
    bad.write_bytes(b'not a pdf')
    with pytest.raises(ValueError):
        service.ingest_document(bad)
    empty = tmp_path / 'empty.pdf'
    make_pdf(empty, '')
    result = service.ingest_document(empty)
    assert result['status'] == 'needs_review'
    assert any('nessun testo' in w.lower() for w in result['warnings'])
    assert service.reprocess_document(result['document_id'])['status'] == 'needs_review'


def test_concurrent_duplicate(tmp_path):
    pdf = tmp_path / 'source.pdf'
    make_pdf(pdf)
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service.ingest_document(pdf), range(2)))
    assert len({r['document_id'] for r in results}) == 1
    assert sorted(r['duplicate'] for r in results) == [False, True]


def test_ocr_preserves_text_and_uncertainty(tmp_path, monkeypatch):
    source = pymupdf.open()
    page = source.new_page(width=200, height=200)
    page.insert_text((20, 40), 'Scan text')
    pix = page.get_pixmap()
    scanned = pymupdf.open()
    scanned.new_page(width=200, height=200).insert_image(pymupdf.Rect(0, 0, 200, 200), stream=pix.tobytes('png'))
    pdf = tmp_path / 'scan.pdf'
    scanned.save(pdf)
    source.close()
    scanned.close()
    class FakeOCR:
        def __init__(self, *args): pass
        def recognize(self, png):
            return {'txts': ['Scan text'], 'boxes': [[[10, 10], [100, 10], [100, 30], [10, 30]]], 'scores': [0.5]}
        def close(self): pass
    monkeypatch.setattr('final_workshop.ingestion.extraction.uploads.RapidOcrBackend', FakeOCR)
    monkeypatch.setattr('final_workshop.ingestion.extraction.uploads.model_manifest', lambda *args: {})
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(pdf)
    assert result['status'] == 'needs_review'
    pages = json.loads((service.storage / result['artifacts']['pages']).read_text())
    assert pages[0]['elements'][0]['method'] == 'ocr'
    assert 'Scan text' in pages[0]['elements'][0]['text']
    assert any('confidenza bassa' in w for w in result['warnings'])


def test_failed_detection_marks_entire_page_for_review(tmp_path, monkeypatch):
    pdf = tmp_path / 'source.pdf'
    make_pdf(pdf)
    def fail(*args):
        raise RuntimeError('simulated detection failure')
    monkeypatch.setattr('final_workshop.ingestion.extraction.uploads.process_native_tables', fail)
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(pdf)
    chunks = json.loads((service.storage / result['artifacts']['chunks']).read_text())
    report = json.loads((service.storage / result['artifacts']['report']).read_text())
    assert chunks and all(c['usage_status'] == 'review_required' for c in chunks)
    assert all('table_detection_failed' in c['reason_codes'] and c['warnings'] for c in chunks)
    assert report['pages'][0]['page'] == 1
    assert 'table_detection_failed' in report['pages'][0]['reason_codes']
    assert service.reprocess_document(result['document_id'])['document_id'] == result['document_id']


def test_empty_page_has_report_and_no_empty_chunk(tmp_path):
    pdf = tmp_path / 'empty.pdf'; make_pdf(pdf, '')
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(pdf)
    assert json.loads((service.storage / result['artifacts']['chunks']).read_text()) == []
    report = json.loads((service.storage / result['artifacts']['report']).read_text())
    assert report['pages'][0]['page'] == 1 and 'no_usable_text' in report['pages'][0]['reason_codes']


def test_old_or_invalid_chunk_contract_is_unknown():
    from final_workshop.ingestion.uploads import chunk_usage
    assert chunk_usage({'text': 'old'}) == 'unknown'
    assert chunk_usage({'usage_contract_version': '1.0', 'usage_status': 'usable_with_checks'}) == 'unknown'
    assert chunk_usage({'usage_contract_version': '1.0', 'usage_status': 'usable_with_checks',
                        'reason_codes': ['table_value_conflict'], 'warnings': [],
                        'document_id': 'doc-x', 'pages': [1], 'needs_review': False}) == 'unknown'


def test_ocr_low_confidence_propagates_to_chunk(tmp_path, monkeypatch):
    source = pymupdf.open(); page = source.new_page(width=200, height=200)
    page.insert_text((20, 40), 'Scan text'); pix = page.get_pixmap()
    scanned = pymupdf.open(); scanned.new_page(width=200, height=200).insert_image(pymupdf.Rect(0, 0, 200, 200), stream=pix.tobytes('png'))
    pdf = tmp_path / 'scan.pdf'; scanned.save(pdf); source.close(); scanned.close()
    class FakeOCR:
        def __init__(self, *args): pass
        def recognize(self, png):
            return {'txts': ['Scan text'], 'boxes': [[[10, 10], [100, 10], [100, 30], [10, 30]]], 'scores': [0.5]}
        def close(self): pass
    monkeypatch.setattr('final_workshop.ingestion.extraction.uploads.RapidOcrBackend', FakeOCR)
    monkeypatch.setattr('final_workshop.ingestion.extraction.uploads.model_manifest', lambda *args: {})
    service = UploadIngestion(tmp_path / 'store', root=ROOT); result = service.ingest_document(pdf)
    chunks = json.loads((service.storage / result['artifacts']['chunks']).read_text())
    assert any('ocr_low_confidence' in c['reason_codes'] and c['needs_review'] for c in chunks)
