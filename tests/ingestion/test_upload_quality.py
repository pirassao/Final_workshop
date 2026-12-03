import tiktoken
from final_workshop.ingestion.upload_quality import evaluate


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
    from final_workshop.ingestion.upload_quality import format_metric
    assert format_metric({'total': 0, 'not_run': 0}) == 'Non applicabile'
    assert format_metric({'total': 0, 'not_run': 2}) == 'Non eseguito; non eseguiti: 2'
    assert format_metric({'total': 3, 'passed': 2, 'percent': 66.67, 'not_run': 0}) == '2/3 (66.7%)'


def test_unreadable_regions_detect_misses_false_positives_and_not_run():
    from final_workshop.ingestion.upload_quality import evaluate_regions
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
    from final_workshop.ingestion.upload_quality import evaluate_regions
    assert evaluate_regions({}, []) == ({}, {}, [])
    metrics, counts, _ = evaluate_regions({'unreadable_regions': []}, [
        {'page': 1, 'unreadable_regions': [{'bbox': [0, 0, 5, 5]}]}])
    assert counts['false_positives'] == 1
    assert metrics['unreadable_precision']['passed'] == 0
