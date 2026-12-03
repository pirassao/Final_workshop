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
