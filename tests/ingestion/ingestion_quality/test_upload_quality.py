import tiktoken
from final_workshop.ingestion.ingestion_quality.upload_quality import evaluate


def test_table_matching_conflicts_and_missing():
    ref = {'pages': 1, 'facts': [], 'tables': [
        {'page': 1, 'bbox': [0, 0, 100, 100], 'headers': ['A', 'B'], 'rows': [['x', 'y']]},
        {'page': 1, 'bbox': [200, 200, 300, 300], 'headers': ['C'], 'rows': []}], 'order': [], 'context': []}
    pages = [{'page': 1, 'elements': [], 'reason_codes': [], 'tables': [
        {'bbox': [0, 0, 100, 100], 'status': 'structured', 'rows': [['A', 'B'], ['x', 'wrong']], 'conflicts': [{}]},
        {'bbox': [400, 400, 500, 500], 'status': 'needs_review', 'conflicts': []}]}]
    result = evaluate(ref, pages, [], 'doc', 512, tiktoken.get_encoding('cl100k_base'))
    assert result['tables']['recognized'] == 1
    assert result['tables']['missed'] == 1
    assert result['tables']['false_positives'] == 1
    assert result['tables']['with_conflicts'] == 1
    assert result['tables']['association_wrong'] == 1
    assert result['tables']['association_unverifiable'] == 1


def test_ocr_failure_and_split_context_are_not_passes():
    ref = {'pages': 2, 'facts': [{'page': 1, 'text': 'missing'}], 'tables': [], 'order': [],
           'context': [{'page': 2, 'items': ['rule', 'exception']}]}
    pages = [{'page': 1, 'elements': [], 'reason_codes': ['ocr_failed'], 'tables': []},
             {'page': 2, 'elements': [{'text': 'rule exception'}], 'reason_codes': [], 'tables': []}]
    chunks = [{'text': 'rule', 'pages': [2], 'document_id': 'doc'}, {'text': 'exception', 'pages': [2], 'document_id': 'doc'}]
    result = evaluate(ref, pages, chunks, 'doc', 512, tiktoken.get_encoding('cl100k_base'))
    assert result['metrics']['extraction_facts']['not_run'] == 1
    assert result['metrics']['extraction_facts']['total'] == 0
    assert result['metrics']['chunk_context']['passed'] == 0


def test_readable_metrics_distinguish_missing_and_non_applicable():
    from final_workshop.ingestion.ingestion_quality.upload_quality import format_metric
    assert format_metric({'total': 0, 'not_run': 0}) == 'Non applicabile'
    assert format_metric({'total': 0, 'not_run': 2}) == 'Non eseguito; non eseguiti: 2'
    assert format_metric({'total': 3, 'passed': 2, 'percent': 66.67, 'not_run': 0}) == '2/3 (66.7%)'


def test_unreadable_regions_detect_misses_false_positives_and_not_run():
    from final_workshop.ingestion.ingestion_quality.upload_quality import evaluate_regions
    ref = {'unreadable_regions': [{'page': 1, 'bbox': [0, 0, 10, 10]},
                                  {'page': 2, 'bbox': [0, 0, 10, 10]},
                                  {'page': 3, 'bbox': [0, 0, 10, 10]}]}
    pages = [{'page': 1, 'reason_codes': [], 'unreadable_regions': [
        {'bbox': [0, 0, 10, 10]}, {'bbox': [20, 20, 30, 30]}]},
        {'page': 2, 'reason_codes': [], 'unreadable_regions': []},
        {'page': 3, 'reason_codes': ['image_detection_failed'], 'unreadable_regions': []}]
    metrics, counts, details = evaluate_regions(ref, pages)
    assert counts == {'expected': 3, 'recognized': 1, 'missed': 1, 'not_run': 1, 'false_positives': 1}
    assert metrics['unreadable_detection']['passed'] == 1
    assert metrics['unreadable_detection']['total'] == 2
    assert metrics['unreadable_precision']['passed'] == 1
    assert {d['status'] for d in details} == {'failed', 'not_run'}


def test_region_annotations_are_optional_and_empty_reference_detects_false_positive():
    from final_workshop.ingestion.ingestion_quality.upload_quality import evaluate_regions
    assert evaluate_regions({}, []) == ({}, {}, [])
    metrics, counts, _ = evaluate_regions({'unreadable_regions': []}, [
        {'page': 1, 'unreadable_regions': [{'bbox': [0, 0, 5, 5]}]}])
    assert counts['false_positives'] == 1
    assert metrics['unreadable_precision']['passed'] == 0


def test_per_document_indexing_verifies_saved_chunks(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace
    from final_workshop.ingestion.ingestion_quality.upload_quality import evaluate_indexing
    from final_workshop.ingestion.indexing.local import LocalVectorStore
    from final_workshop.ingestion.indexing.service import DocumentIndexer
    from final_workshop.ingestion.uploads import UploadIngestion
    import json

    root = Path(__file__).resolve().parents[3]
    ingestion = UploadIngestion(tmp_path / 'storage', root=root)
    record = ingestion.ingest_document(root / 'StdForQuality_RAG/documents/native_text/01_testo_digitale.pdf')
    chunks = json.loads((ingestion.storage / record['artifacts']['chunks']).read_text())
    class Embedding:
        config = SimpleNamespace(dimensions=2)
        def embed(self, texts): return [[1.0, 0.5] for _ in texts]
    indexer = DocumentIndexer(ingestion, Embedding(), LocalVectorStore(tmp_path/'vectors.sqlite3', 'test', 2))
    metrics, details = evaluate_indexing(indexer, record, chunks)
    assert metrics['embedding']['passed'] == metrics['indexing']['passed'] == 1
    assert not details
    assert evaluate_indexing(indexer, record, [])[0]['indexing']['status'] == 'not_applicable'


def test_summary_files_separate_categories_and_documents(tmp_path):
    from final_workshop.ingestion.ingestion_quality.upload_quality import metric, write_summary_files
    summary = {'created_at': 'today', 'complete': False, 'categories': {'native_text': {
        'documents': 1, 'errors': 0, 'upload': {k: metric(1, 1) for k in ('accepted','integrity','duplicate')},
        'metrics': {'indexing': metric(1, 1)}, 'tables': {}, 'statuses': {'completed': 1}}},
        'documents': [{'path': 'document.pdf', 'category': 'native_text', 'upload': {},
                       'metrics': {'indexing': metric(1, 1)}, 'tables': {}, 'details': []}]}
    write_summary_files(summary, tmp_path)
    aggregate = (tmp_path/'aggregate_results.txt').read_text()
    document = (tmp_path/'non_aggregate_results.txt').read_text()
    assert 'Testo digitale' in aggregate and 'document.pdf' not in aggregate
    assert 'document.pdf' in document and 'Esecuzione (UTC): today' in document
    assert 'Indicizzazione e rilettura dei chunk' in aggregate and 'Indicizzazione e rilettura dei chunk' in document


def test_failed_embeddings_are_not_reported_as_success_or_indexed(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace
    import json
    from final_workshop.ingestion.ingestion_quality.upload_quality import evaluate_indexing
    from final_workshop.ingestion.indexing.local import LocalVectorStore
    from final_workshop.ingestion.indexing.service import DocumentIndexer
    from final_workshop.ingestion.uploads import UploadIngestion

    root = Path(__file__).resolve().parents[3]
    ingestion = UploadIngestion(tmp_path / 'storage', root=root)
    record = ingestion.ingest_document(root / 'StdForQuality_RAG/documents/native_text/01_testo_digitale.pdf')
    chunks = json.loads((ingestion.storage / record['artifacts']['chunks']).read_text())
    class FailedEmbedding:
        config = SimpleNamespace(dimensions=2)
        def embed(self, texts): raise RuntimeError('provider unavailable')
    indexer = DocumentIndexer(ingestion, FailedEmbedding(), LocalVectorStore(tmp_path/'vectors.sqlite3', 'test', 2))
    metrics, details = evaluate_indexing(indexer, record, chunks)
    assert metrics['embedding']['passed'] == 0 and metrics['embedding']['total'] == 1
    assert metrics['indexing']['status'] == 'not_run'
    assert details[0]['check'] == 'embedding'


def test_new_runs_preserve_previous_run_and_summaries(tmp_path, monkeypatch):
    import hashlib
    import json
    import sys
    import pymupdf
    from final_workshop.ingestion.ingestion_quality import upload_quality

    pdf = tmp_path / 'blank.pdf'
    with pymupdf.open() as document:
        document.new_page()
        document.save(pdf)
    reference = tmp_path / 'references.json'
    reference.write_text(json.dumps({'documents': [{
        'path': str(pdf), 'category': 'unreadable', 'notes': '',
        'sha256': hashlib.sha256(pdf.read_bytes()).hexdigest(), 'pages': 1,
        'facts': [], 'tables': [], 'order': [], 'context': [],
    }]}))
    monkeypatch.setattr(upload_quality, 'REFERENCES', reference)
    output = tmp_path / 'results'
    monkeypatch.setattr(sys, 'argv', ['quality', '--skip-indexing', '--output', str(output)])
    assert upload_quality.main() == 0
    previous = next(output.glob('run-*'))
    assert upload_quality.main() == 0
    runs = list(output.glob('run-*'))
    assert len(runs) == 2 and previous.exists()
    for run in runs:
        assert (run / 'aggregate_results.txt').is_file()
        assert (run / 'non_aggregate_results.txt').is_file()
        assert 'blank.pdf' not in (run / 'aggregate_results.txt').read_text()
        assert 'blank.pdf' in (run / 'non_aggregate_results.txt').read_text()
