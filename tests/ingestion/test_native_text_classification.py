import json
from pathlib import Path

import pymupdf
import pytest

from final_workshop.ingestion.uploads import UploadIngestion

ROOT = Path(__file__).resolve().parents[2]


def load(service, result):
    return [json.loads((service.storage / result['artifacts'][name]).read_text())
            for name in ('pages', 'chunks', 'report')]


@pytest.mark.parametrize('name,phrases', [
    ('01_testo_digitale.pdf', ['Housing Directorate', 'inspection does not mean']),
    ('02_elenchi_puntati_e_numerati.pdf', ['Confirm the location', '1. Write a clear title', '·']),
    ('04_numeri_date_negazioni.pdf', ['CASE-0100', '04/12/2026', '020 5550 0182',
                                       '10 days, not 10 hours', '100.50', 'repair_pending']),
    ('06_titoli_paragrafi_eccezioni.pdf', ['This rule does not apply', 'does not automatically book']),
])
def test_original_text_not_misclassified(tmp_path, name, phrases):
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(ROOT / 'StdForQuality_RAG/documents/native_text' / name)
    pages, chunks, report = load(service, result)
    assert result['status'] == 'completed'
    assert chunks and all(c['type'] == 'text' and c['usage_status'] == 'usable_with_checks' for c in chunks)
    assert all(t['classification'] == 'ordinary_text' and t['classification_reason'] and t['classification_signals']
               for page in pages for t in page['tables'])
    combined = '\n'.join(c['text'] for c in chunks)
    assert all(phrase in combined for phrase in phrases)
    assert all(c['document_id'] == result['document_id'] and c['pages'] == [1] for c in chunks)
    assert report['pages'][0]['table_candidates'][0]['classification'] == 'ordinary_text'


def test_new_holdout_paragraphs_and_aligned_table(tmp_path):
    doc = pymupdf.open(); page = doc.new_page()
    page.insert_text((50, 80), 'Independent sample: public service notes and ordinary paragraphs.', fontsize=11)
    lines = [
        'A visitor can report a damaged entrance after an inspection has taken place.',
        'The inspection record describes observations and is not proof of completed work.',
        'The officer should consult the case record before explaining any repair status.',
        'A target date is not a confirmed appointment and must not be presented as one.',
        'The service should preserve both the information and any important conditions.',
    ]
    for i, line in enumerate(lines): page.insert_text((50, 120 + 28*i), line, fontsize=10)
    prose = tmp_path / 'holdout.pdf'; doc.save(prose); doc.close()
    service = UploadIngestion(tmp_path / 'store', root=ROOT)
    result = service.ingest_document(prose); pages, chunks, report = load(service, result)
    assert result['status'] == 'completed'
    assert all(c['type'] == 'text' for c in chunks)
    assert all(line in '\n'.join(c['text'] for c in chunks) for line in lines)
    doc = pymupdf.open(); page = doc.new_page()
    for i, row in enumerate([('Category', 'Interval', 'Rule'), ('Pipe', '4 hours', 'Urgent'),
                              ('Gate', '5 days', 'Routine'), ('Door', '2 days', 'Priority')]):
        for x, word in zip((50, 180, 310), row): page.insert_text((x, 100 + i*30), word)
    table = tmp_path / 'ambiguous.pdf'; doc.save(table); doc.close()
    result = service.ingest_document(table); pages, chunks, report = load(service, result)
    assert not any(c['type'] == 'table' for c in chunks)
    assert any(c['usage_status'] == 'review_required' for c in chunks)
    assert any(t['status'] == 'needs_review' for t in pages[0]['tables'])
