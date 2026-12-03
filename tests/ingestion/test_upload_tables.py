import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import tiktoken

from final_workshop.ingestion.extraction.upload_tables import process_native_tables
from final_workshop.ingestion.uploads import UploadIngestion

ROOT = Path(__file__).resolve().parents[2]


def load_result(service, result):
    return [json.loads((service.storage / result['artifacts'][name]).read_text()) for name in ('pages', 'chunks')]


def test_real_table_preserves_rows_and_does_not_duplicate(tmp_path):
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_tables/02_tabella_digitale.pdf')
    pages, chunks = load_result(service, result)
    table = pages[0]['tables'][0]
    assert table['status'] == 'structured'
    assert table['rows'][1] == ['Emergency', 'Major water leak', '4 hours']
    assert table['cells'][3]['page'] == 1 and table['cells'][3]['bbox']
    chunk = next(c for c in chunks if c['type'] == 'table')
    assert '| Emergency | Major water leak | 4 hours |' in chunk['text']
    assert chunk['pages'] == [1] and chunk['document_id'] == result['document_id']
    assert chunk['table_id'] == table['table_id'] and len(chunk['row_ids']) == 3
    assert all('Emergency' not in c['text'] for c in chunks if c['type'] == 'text')
    assert any('Synthetic example' in c['text'] for c in chunks if c['type'] == 'text')
    original_id = result['document_id']
    again = service.reprocess_document(original_id)
    assert again['document_id'] == original_id and again['status'] == 'needs_review'


def test_grouping_notes_and_long_rows():
    with pymupdf.open(ROOT / 'StdForQuality_RAG/documents/native_tables/02_tabella_digitale.pdf') as pdf:
        page = pdf[0]
        native = [{'text': b[4].strip(), 'bbox': list(b[:4]), 'method': 'native'} for b in page.get_text('blocks') if b[4].strip()]
        native.append({'text': 'Note: Times start at registration.', 'bbox': [55, 270, 250, 280], 'method': 'native'})
        encoding = tiktoken.get_encoding('cl100k_base')
        candidates, chunks, excluded, warnings = process_native_tables(page, native, 'doc-test', encoding, SimpleNamespace(target_tokens=30, max_tokens=100))
        assert len(chunks) > 1 and excluded
        assert all('| Priority | Example | Target |' in c['text'] and 'Note: Times start at registration.' in c['text'] for c in chunks)
        candidates, chunks, excluded, warnings = process_native_tables(page, native, 'doc-test', encoding, SimpleNamespace(target_tokens=5, max_tokens=6))
        assert not chunks and not excluded
        assert any('oltre il limite' in w for w in warnings)


def test_empty_cell_is_preserved_in_structured_chunk(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    xs = [50, 180, 310]
    for x in xs:
        page.draw_line((x, 100), (x, 220))
    for y in (100, 140, 180, 220):
        page.draw_line((50, y), (310, y))
    for x, y, value in [(60, 125, 'Type'), (190, 125, 'Value'), (60, 165, 'First'),
                        (190, 165, 'One'), (60, 205, 'Second')]:
        page.insert_text((x, y), value)
    path = tmp_path / 'empty_cell.pdf'
    doc.save(path)
    doc.close()
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(path)
    pages, chunks = load_result(service, result)
    assert pages[0]['tables'][0]['status'] == 'structured'
    assert any('| Second |  |' in c['text'] for c in chunks if c['type'] == 'table')


def test_two_tables_on_one_page(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    for top, prefix in [(100, 'Alpha'), (300, 'Beta')]:
        for x in (50, 180, 310):
            page.draw_line((x, top), (x, top + 80))
        for y in (top, top + 40, top + 80):
            page.draw_line((50, y), (310, y))
        for x, y, value in [(60, top + 25, 'Type'), (190, top + 25, 'Value'),
                            (60, top + 65, prefix), (190, top + 65, '42')]:
            page.insert_text((x, y), value)
    path = tmp_path / 'two.pdf'
    doc.save(path)
    doc.close()
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(path)
    pages, chunks = load_result(service, result)
    assert len(pages[0]['tables']) == 2
    structured = [c for c in chunks if c['type'] == 'table']
    assert len(structured) == 2
    assert any('| Alpha | 42 |' in c['text'] for c in structured)
    assert any('| Beta | 42 |' in c['text'] for c in structured)


def test_examples_empty_cells_and_borderless(tmp_path):
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    empty = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_tables/06_tabella_celle_vuote.pdf')
    pages, chunks = load_result(service, empty)
    text = next(c['text'] for c in chunks if c['type'] == 'table')
    assert '| CASE-102 | South block |  | Reported |' in text
    assert '| CASE-103 |  | 18 June | Pending |' in text
    assert pages[0]['tables'][0]['strategy'] == 'lines'
    borderless = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_tables/05_tabella_senza_bordi_verticali.pdf')
    pages, chunks = load_result(service, borderless)
    table = pages[0]['tables'][0]
    text = next(c['text'] for c in chunks if c['type'] == 'table')
    assert table['strategy'] == 'text' and len(table['raw_rows']) > len(table['rows'])
    assert '| Repairs | Phone | Mon-Fri | REP-01 |' in text
    assert '| Complaints | Letter | Mon-Fri | COM-05 |' in text
    assert not any('REP-01' in c['text'] for c in chunks if c['type'] == 'text')


def test_text_alignment_without_table_lines_is_not_certified(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    for i, row in enumerate([('Name', 'Role', 'Region'), ('Alice', 'Worker', 'North'),
                              ('Bob', 'Manager', 'South'), ('Carol', 'Worker', 'West')]):
        for x, word in zip((50, 180, 310), row):
            page.insert_text((x, 100 + i * 30), word)
    path = tmp_path / 'columns.pdf'
    doc.save(path)
    doc.close()
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(path)
    pages, chunks = load_result(service, result)
    assert not any(c['type'] == 'table' for c in chunks)
    assert all(t['status'] == 'needs_review' for t in pages[0]['tables'])
    assert any('Alice' in c['text'] for c in chunks)


def test_image_over_blank_cell_requires_review():
    with pymupdf.open(ROOT / 'StdForQuality_RAG/documents/native_tables/06_tabella_celle_vuote.pdf') as pdf:
        page = pdf[0]
        native = [{'text': b[4].strip(), 'bbox': list(b[:4]), 'method': 'native'} for b in page.get_text('blocks') if b[4].strip()]
        class PageWithImage:
            def __getattr__(self, name):
                return getattr(page, name)
            def get_image_info(self, **kwargs):
                return [{'bbox': (325, 182, 350, 195)}]
        tables, chunks, excluded, warnings = process_native_tables(
            PageWithImage(), native, 'doc-test', tiktoken.get_encoding('cl100k_base'),
            SimpleNamespace(target_tokens=400, max_tokens=512))
        assert tables[0]['status'] == 'needs_review'
        assert not chunks and not excluded
        assert any('sovrapposta a immagine' in w for w in warnings)


def test_merged_cells_require_review(tmp_path):
    doc = pymupdf.open(); page = doc.new_page()
    for y in (100, 140, 180, 220):
        page.draw_line((50, y), (310, y))
    for x in (50, 310):
        page.draw_line((x, 100), (x, 220))
    page.draw_line((180, 100), (180, 180))
    for x, y, value in [(60, 125, 'Type'), (190, 125, 'Value'), (60, 165, 'First'),
                        (190, 165, 'One'), (60, 205, 'Merged row')]:
        page.insert_text((x, y), value)
    path = tmp_path / 'merged.pdf'; doc.save(path); doc.close()
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(path)
    pages, chunks = load_result(service, result)
    assert pages[0]['tables'][0]['status'] == 'needs_review'
    assert not any(c['type'] == 'table' for c in chunks)
    assert any('Merged row' in c['text'] for c in chunks)


def test_long_table_conflicts_remain_with_chunks_and_original_values(tmp_path):
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_tables/08_tabella_lunga_multipagina.pdf')
    pages, chunks = load_result(service, result)
    assert result['status'] == 'needs_review'
    assert len(pages) == 3
    for page in pages:
        table = page['tables'][0]
        assert table['status'] == 'structured' and table['alternative_detections']
        conflict = next(c for c in table['conflicts'] if c['line_value'] == '10 days')
        assert conflict['text_value'] == '10 day'
        assert conflict['source_words'] == ['10', 'days'] and conflict['bbox']
        assert conflict['decision'] == 'line_value_supported_by_native_words'
        relevant = [c for c in chunks if c['type'] == 'table' and conflict['row_id'] in c['row_ids']]
        assert len(relevant) == 1 and relevant[0]['needs_review']
        assert conflict in relevant[0]['conflicts'] and relevant[0]['warnings']
        assert '| REP-009 | Block 1 | Repair task 09 | 10 days |' in relevant[0]['text'] if page['page'] == 1 else True


def test_disagreement_with_missing_native_word_is_not_published():
    with pymupdf.open(ROOT / 'StdForQuality_RAG/documents/native_tables/08_tabella_lunga_multipagina.pdf') as pdf:
        page = pdf[0]
        native = [{'text': b[4].strip(), 'bbox': list(b[:4]), 'method': 'native'} for b in page.get_text('blocks') if b[4].strip()]
        class PageMissingWord:
            def __getattr__(self, name): return getattr(page, name)
            def get_text(self, kind, **kwargs):
                values = page.get_text(kind, **kwargs)
                if kind == 'words':
                    for i, word in enumerate(values):
                        if word[4] == 'days' and word[1] > 350:
                            return values[:i] + values[i + 1:]
                return values
        tables, chunks, excluded, warnings = process_native_tables(
            PageMissingWord(), native, 'doc-test', tiktoken.get_encoding('cl100k_base'),
            SimpleNamespace(target_tokens=400, max_tokens=512))
        assert tables[0]['status'] == 'needs_review'
        assert tables[0]['conflicts'] and all(c['decision'] == 'unresolved' for c in tables[0]['conflicts'])
        assert not chunks and not excluded
        assert any('non coerente' in w for w in warnings)


def test_significant_conflict_is_never_silently_discarded():
    with pymupdf.open(ROOT / 'StdForQuality_RAG/documents/native_tables/08_tabella_lunga_multipagina.pdf') as pdf:
        page = pdf[0]
        native = [{'text': b[4].strip(), 'bbox': list(b[:4]), 'method': 'native'} for b in page.get_text('blocks') if b[4].strip()]
        class AlternateTable:
            def __init__(self, table): self.table = table
            def __getattr__(self, name): return getattr(self.table, name)
            def extract(self):
                rows = self.table.extract()
                for row in rows:
                    if row and row[0] == 'REP-009': row[3] = '10 hours'
                return rows
        class PageWithAlternative:
            def __getattr__(self, name): return getattr(page, name)
            def find_tables(self, **kwargs):
                found = page.find_tables(**kwargs)
                if kwargs.get('strategy') == 'text':
                    return SimpleNamespace(tables=[AlternateTable(t) for t in found.tables])
                return found
        tables, chunks, excluded, warnings = process_native_tables(
            PageWithAlternative(), native, 'doc-test', tiktoken.get_encoding('cl100k_base'),
            SimpleNamespace(target_tokens=400, max_tokens=512))
        conflict = next(c for c in tables[0]['conflicts'] if c['text_value'] == '10 hours')
        assert conflict['line_value'] == '10 days'
        containing = next(c for c in chunks if conflict['row_id'] in c['row_ids'])
        assert containing['needs_review'] and conflict in containing['conflicts']
        assert containing['usage_status'] == 'review_required'
        assert containing['reason_codes'] == ['table_value_conflict']
        assert any('verificare' in w.lower() for w in containing['warnings'])


def test_ambiguous_table_isolated_as_unstructured(tmp_path):
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_tables/11_tabella_matrice_senza_bordi.pdf')
    pages, chunks = load_result(service, result)
    assert any(t['status'] == 'needs_review' for t in pages[0]['tables'])
    table_chunks = [c for c in chunks if c['type'] == 'unstructured_table']
    assert table_chunks and any('Communal pipes' in c['text'] for c in table_chunks)
    assert all(c['usage_status'] == 'review_required' and 'table_structure_unverified' in c['reason_codes'] for c in table_chunks)
    assert all(c['document_id'] == result['document_id'] and c['pages'] == [1] and c['warnings'] for c in table_chunks)
    assert not any('Communal pipes' in c['text'] and c['usage_status'] == 'usable_with_checks' for c in chunks)
    again = service.reprocess_document(result['document_id'])
    _, updated = load_result(service, again)
    assert any(c['type'] == 'unstructured_table' and c['reason_codes'] for c in updated)


def test_conflicts_and_unaffected_rows_have_separate_usage_states(tmp_path):
    from final_workshop.ingestion.uploads import chunk_usage
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_tables/08_tabella_lunga_multipagina.pdf')
    pages, chunks = load_result(service, result)
    table_chunks = [c for c in chunks if c['type'] == 'table' and c['pages'] == [1]]
    conflict = next(c for c in table_chunks if c['conflicts'])
    assert chunk_usage(conflict) == 'review_required'
    assert conflict['reason_codes'] == ['table_value_conflict']
    assert any(x['line_value'] == '10 days' and x['text_value'] == '10 day' for x in conflict['conflicts'])
    assert any(chunk_usage(c) == 'usable_with_checks' for c in table_chunks)
    assert all(c['document_id'] == result['document_id'] and c['pages'] == [1] for c in table_chunks)
