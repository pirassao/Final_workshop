"""Valutazione ripetibile del percorso upload sui PDF di esempio."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pymupdf
import tiktoken

from final_workshop.ingestion.config import load_config
from final_workshop.ingestion.uploads import UploadIngestion, chunk_usage

ROOT = Path(__file__).resolve().parents[3]
REFERENCES = ROOT / 'example/quality/references.json'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized(value):
    return ' '.join(str(value or '').split()).casefold()


def metric(success, total):
    return {'passed': success, 'total': total, 'percent': round(100 * success / total, 2) if total else None,
            'status': 'measured' if total else 'not_applicable'}


def overlap(a, b):
    a, b = pymupdf.Rect(a), pymupdf.Rect(b)
    intersection = a & b
    return intersection.get_area() / min(a.get_area(), b.get_area()) if a.get_area() and b.get_area() else 0


def evaluate_regions(ref, pages):
    if 'unreadable_regions' not in ref:
        return {}, {}, []
    expected = ref['unreadable_regions']
    actual = [(page['page'], area) for page in pages for area in page.get('unreadable_regions', [])]
    page_map = {page['page']: page for page in pages}
    used, found, unavailable, details = set(), 0, 0, []
    for item in expected:
        page = page_map.get(item['page'])
        if not page or 'image_detection_failed' in page.get('reason_codes', []):
            unavailable += 1
            details.append({'check': 'unreadable_detection', 'page': item['page'], 'status': 'not_run'})
            continue
        choices = [(overlap(item['bbox'], area['bbox']), i) for i, (number, area) in enumerate(actual)
                   if number == item['page'] and i not in used]
        score, index = max(choices, default=(0, None))
        if score >= .5:
            used.add(index)
            found += 1
        else:
            details.append({'check': 'unreadable_detection', 'page': item['page'],
                            'expected': item['bbox'], 'status': 'failed'})
    # Do not call detections on pages with failed image inspection false positives.
    false_positives = sum(i not in used and 'image_detection_failed' not in page_map[number].get('reason_codes', [])
                          for i, (number, _) in enumerate(actual))
    result = metric(found, len(expected) - unavailable)
    result['not_run'] = unavailable
    if unavailable and not result['total']:
        result['status'] = 'not_run'
    eligible = sum('image_detection_failed' not in page_map[number].get('reason_codes', []) for number, _ in actual)
    precision = metric(eligible - false_positives, eligible)
    return {'unreadable_detection': result, 'unreadable_precision': precision}, {
        'expected': len(expected), 'recognized': found, 'missed': len(expected) - unavailable - found,
        'not_run': unavailable, 'false_positives': false_positives}, details


def evaluate(ref, pages, chunks, document_id, max_tokens, encoding):
    metrics, details = {}, []
    page_map = {p['page']: p for p in pages}
    def available(page):
        p = page_map.get(page)
        return bool(p) and not any(r in p.get('reason_codes', []) for r in ('ocr_failed', 'native_text_extraction_failed', 'no_usable_text'))
    def text_for(page):
        return normalized(' '.join(e['text'] for e in page_map.get(page, {}).get('elements', [])))
    for key, source in [('extraction_facts', 'page'), ('chunk_facts', 'chunk')]:
        passed = total = skipped = 0
        for fact in ref['facts']:
            if not available(fact['page']):
                skipped += 1
                details.append({'check': key, 'page': fact['page'], 'expected': fact['text'], 'status': 'not_run'})
                continue
            haystack = text_for(fact['page']) if source == 'page' else normalized(' '.join(c['text'] for c in chunks if fact['page'] in c['pages']))
            ok = normalized(fact['text']) in haystack
            passed += ok; total += 1
            if not ok: details.append({'check': key, 'page': fact['page'], 'expected': fact['text'], 'status': 'failed'})
        metrics[key] = metric(passed, total); metrics[key]['not_run'] = skipped
        if skipped and not total: metrics[key]['status'] = 'not_run'
    for key, source in [('reading_order', 'page'), ('chunk_context', 'chunk')]:
        passed = total = skipped = 0
        for check in ref.get('order' if source == 'page' else 'context', []):
            if not available(check['page']): skipped += 1; continue
            texts = [text_for(check['page'])] if source == 'page' else [normalized(c['text']) for c in chunks if check['page'] in c['pages']]
            def ordered(text):
                pos = -1
                for item in check['items']:
                    pos = text.find(normalized(item), pos + 1)
                    if pos < 0: return False
                return True
            ok = any(ordered(t) for t in texts); passed += ok; total += 1
            if not ok: details.append({'check': key, 'page': check['page'], 'expected': check['items'], 'status': 'failed'})
        metrics[key] = metric(passed, total); metrics[key]['not_run'] = skipped
        if skipped and not total: metrics[key]['status'] = 'not_run'
    checks = {
        'chunk_nonempty': lambda c: bool(c.get('text','').strip()),
        'chunk_tokens': lambda c: len(encoding.encode(c.get('text',''))) <= max_tokens,
        'chunk_provenance': lambda c: c.get('document_id') == document_id and bool(c.get('pages')) and all(type(p) is int and 1 <= p <= ref['pages'] for p in c['pages']),
        'chunk_uncertainty': lambda c: not any(set(page_map.get(p, {}).get('reason_codes', [])) - {'table_structure_unverified', 'table_value_conflict'} and chunk_usage(c) != 'review_required' for p in c.get('pages', [])),
        'chunk_table_uncertainty': lambda c: (c.get('type') != 'unstructured_table' and not c.get('conflicts')) or
            (chunk_usage(c) == 'review_required' and bool(c.get('reason_codes')) and bool(c.get('warnings'))),
    }
    for name, check in checks.items():
        values = [check(c) for c in chunks]; metrics[name] = metric(sum(values), len(values))
        for c, ok in zip(chunks, values):
            if not ok: details.append({'check':name,'chunk_id':c.get('chunk_id'),'status':'failed'})
    candidates = [(p['page'], t) for p in pages for t in p.get('tables', []) if t.get('classification') != 'ordinary_text' and t.get('status') != 'ordinary_text']
    used = set(); matched = []; unavailable = 0
    for expected in ref['tables']:
        page = expected['page']
        if page not in page_map or 'table_detection_failed' in page_map[page].get('reason_codes', []):
            unavailable += 1; details.append({'check':'table_detection','page':page,'status':'not_run'}); continue
        choices = [(overlap(expected['bbox'], t['bbox']), i, t) for i, (p,t) in enumerate(candidates) if p == page and i not in used]
        score, idx, table = max(choices, default=(0, None, None), key=lambda x:x[0])
        if score < .5:
            details.append({'check':'table_detection','page':page,'bbox':expected['bbox'],'status':'failed'}); continue
        used.add(idx); matched.append((expected, table))
    tables = {'expected':len(ref['tables']), 'detection_not_run':unavailable, 'recognized':len(matched),
              'missed':len(ref['tables'])-unavailable-len(matched), 'false_positives':len(candidates)-len(used),
              'needs_review':sum(t['status']=='needs_review' for _,t in matched),
              'with_conflicts':sum(bool(t.get('conflicts')) for _,t in matched), 'association_correct':0,
              'association_wrong':0, 'association_unverifiable':0}
    for expected, table in matched:
        expected_rows = [expected['headers'], *expected['rows']]
        for row in expected_rows:
            if table.get('status') != 'structured': tables['association_unverifiable'] += 1; continue
            ok = any([normalized(v) for v in actual] == [normalized(v) for v in row] for actual in table.get('rows', []))
            tables['association_correct' if ok else 'association_wrong'] += 1
            if not ok: details.append({'check':'table_row','page':expected['page'],'expected':row,'status':'failed'})
    metrics['table_recognition'] = metric(len(matched), len(ref['tables']) - unavailable)
    metrics['table_recognition']['not_run'] = unavailable
    if unavailable and not metrics['table_recognition']['total']: metrics['table_recognition']['status'] = 'not_run'
    # Missing tables make their row associations unverifiable.
    for expected in ref['tables']:
        if not any(expected is e for e, _ in matched): tables['association_unverifiable'] += 1 + len(expected['rows'])
    header_passed = header_total = 0
    for expected, table in matched:
        if table.get('status') != 'structured':
            continue
        for chunk in (c for c in chunks if c.get('table_id') == table.get('table_id')):
            header_total += 1
            ok = all(normalized(h) in normalized(chunk.get('text', '')) for h in expected['headers'])
            header_passed += ok
            if not ok:
                details.append({'check': 'chunk_table_headers', 'chunk_id': chunk.get('chunk_id'), 'status': 'failed'})
    metrics['chunk_table_headers'] = metric(header_passed, header_total)
    area_metrics, areas, area_details = evaluate_regions(ref, pages)
    metrics.update(area_metrics); details.extend(area_details)
    return {'metrics':metrics,'tables':tables,'unreadable_areas':areas,'details':details}


CATEGORY_LABELS = {'unreadable': 'Pagine sintetiche senza testo', 'native_text': 'Testo digitale', 'native_tables': 'Tabelle digitali',
                   'scanner_text': 'Testo scannerizzato', 'table_foto': 'Foto di tabelle simulate'}
METRIC_LABELS = {
    'extraction_facts': 'Informazioni attese trovate nell’estrazione',
    'reading_order': 'Ordine di lettura', 'table_recognition': 'Tabelle riconosciute',
    'chunk_facts': 'Informazioni attese presenti nei chunk', 'chunk_context': 'Contesto conservato nei chunk',
    'chunk_nonempty': 'Chunk con testo', 'chunk_tokens': 'Chunk entro il limite di token',
    'chunk_provenance': 'Provenienza dei chunk', 'chunk_uncertainty': 'Segnalazione di incertezza nei chunk',
    'chunk_table_headers': 'Intestazioni conservate nei chunk tabellari',
    'chunk_table_uncertainty': 'Incertezza tabellare presente nei chunk',
    'unreadable_detection': 'Aree illeggibili annotate individuate',
    'unreadable_precision': 'Aree segnalate corrispondenti alle annotazioni',
    'expected_status': 'Esito di caricamento atteso',
    'unreadable_count': 'Numero di aree illeggibili atteso',
}
GROUPS = [('Estrazione', ('extraction_facts', 'reading_order', 'table_recognition')),
          ('Chunking', ('chunk_facts', 'chunk_context', 'chunk_nonempty', 'chunk_tokens',
                        'chunk_provenance', 'chunk_uncertainty', 'chunk_table_uncertainty', 'chunk_table_headers')),
          ('Aree illeggibili', ('unreadable_detection', 'unreadable_precision', 'unreadable_count', 'expected_status'))]


def format_metric(value):
    if not value['total']:
        result = 'Non eseguito' if value.get('not_run') else 'Non applicabile'
    else:
        result = f"{value['passed']}/{value['total']} ({value['percent']:.1f}%)"
    if value.get('not_run'):
        result += f"; non eseguiti: {value['not_run']}"
    return result


def format_tables(tables):
    if not tables:
        return []
    return [f"    Attese: {tables.get('expected', 0)} | Riconosciute: {tables.get('recognized', 0)} | "
            f"Non riconosciute: {tables.get('missed', 0)} | Non valutate: {tables.get('detection_not_run', 0)}",
            f"    Falsi positivi: {tables.get('false_positives', 0)} | Da revisionare: {tables.get('needs_review', 0)} | "
            f"Con conflitti: {tables.get('with_conflicts', 0)}",
            f"    Righe/intestazioni annotate: {tables.get('association_correct', 0)} corrette, "
            f"{tables.get('association_wrong', 0)} errate, {tables.get('association_unverifiable', 0)} non verificabili"]


def format_areas(areas):
    if not areas:
        return []
    return [f"    Attese: {areas.get('expected', 0)} | Riconosciute: {areas.get('recognized', 0)} | "
            f"Mancate: {areas.get('missed', 0)} | Non valutate: {areas.get('not_run', 0)} | "
            f"Falsi positivi: {areas.get('false_positives', 0)}"]


def render_report(report):
    lines = ['CONTROLLO QUALITÀ — UPLOAD, ESTRAZIONE E CHUNKING', '=' * 58,
             f"Esecuzione (UTC): {report['created_at']}",
             f"PDF valutati: {len(report['documents'])}",
             f"Esecuzione completa: {'sì' if report.get('complete') else 'no'}",
             'Le percentuali riguardano solo i controlli annotati, non tutto il contenuto dei PDF.',
             'Una tabella può essere sia da revisionare sia avere conflitti.', '', 'RIEPILOGO PER CATEGORIA', '=' * 58]
    for key, category in report['categories'].items():
        lines += ['', f"{CATEGORY_LABELS.get(key, key)} ({key}) — {category['documents']} PDF",
                  f"  Errori di elaborazione: {category['errors']}", '  Upload:']
        for name, label in [('accepted', 'Caricati correttamente'), ('integrity', 'Originali integri'), ('duplicate', 'Duplicati riconosciuti')]:
            lines.append(f"    {label}: {format_metric(category['upload'][name])}")
        for group, keys in GROUPS:
            lines.append(f'  {group}:')
            for name in keys:
                if name in category['metrics']:
                    lines.append(f"    {METRIC_LABELS[name]}: {format_metric(category['metrics'][name])}")
        lines.append('  Dettaglio tabelle:')
        lines.extend(format_tables(category['tables']))
        lines.append('  Dettaglio aree illeggibili annotate:')
        lines.extend(format_areas(category.get('unreadable_areas', {})))
        lines.append('  Stati: ' + ', '.join(f'{name}: {count}' for name, count in category.get('statuses', {}).items()))
    lines += ['', 'RISULTATI PER PDF', '=' * 58]
    for key in report['categories']:
        lines += ['', f"--- {CATEGORY_LABELS.get(key, key)} ---"]
        for doc in (d for d in report['documents'] if d['category'] == key):
            status = {'completed': 'completato', 'needs_review': 'da revisionare', 'failed': 'fallito', 'rejected': 'rifiutato'}.get(doc.get('ingestion_status'), 'non elaborato')
            lines += ['', f"PDF: {Path(doc['path']).name}", f"  Percorso: {doc['path']}", f'  Stato ingestion: {status}']
            if doc.get('notes'): lines.append(f"  Nota: {doc['notes']}")
            if doc.get('error'): lines.append(f"  Errore: {doc['error']}")
            if doc['upload']:
                lines.append('  Upload: ' + '; '.join(f"{label}: {'sì' if doc['upload'][name] else 'no'}" for name, label in [('accepted', 'caricato'), ('integrity', 'originale integro'), ('duplicate', 'duplicato riconosciuto')] if name in doc['upload']))
            for group, keys in GROUPS:
                lines.append(f'  {group}:')
                for name in keys:
                    if name in doc['metrics']:
                        lines.append(f"    {METRIC_LABELS[name]}: {format_metric(doc['metrics'][name])}")
            lines.append('  Dettaglio tabelle:')
            lines.extend(format_tables(doc['tables']))
            lines.append('  Dettaglio aree illeggibili annotate:')
            lines.extend(format_areas(doc.get('unreadable_areas', {})))
            if doc['details']:
                lines.append('  Controlli da verificare:')
                for detail in doc['details']:
                    label = METRIC_LABELS.get(detail['check'], {'table_detection': 'Riconoscimento tabella', 'table_row': 'Riga tabellare'}.get(detail['check'], detail['check']))
                    state = 'non eseguito' if detail['status'] == 'not_run' else 'non superato'
                    place = f", pagina {detail['page']}" if 'page' in detail else ''
                    lines.append(f"    - {label}{place}: {state}")
                    if 'expected' in detail: lines.append(f"      Atteso: {detail['expected']}")
                    if 'chunk_id' in detail: lines.append(f"      Chunk: {detail['chunk_id']}")
            elif doc['metrics']:
                lines.append('  Nessun controllo annotato fallito.')
            else:
                lines.append('  Controlli non disponibili.')
    if 'comparison' in report:
        lines += ['', 'CONFRONTO CON ESECUZIONE PRECEDENTE', '=' * 58,
                  'Comparabile: ' + ('sì' if report['comparison']['comparable'] else 'no, PDF o riferimenti differenti')]
        if report['comparison']['comparable']:
            lines.append('I valori precedenti sono disponibili nel report JSON.')
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description='Valuta upload, estrazione e chunking dei PDF di esempio.')
    parser.add_argument('--output', type=Path, default=ROOT/'output/upload-quality')
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    references = json.loads(REFERENCES.read_text()); config_path = ROOT/'config/latentia-document-preparation.json'
    config = load_config(config_path); encoding = tiktoken.get_encoding(config.chunking.tokenizer)
    run = args.output.resolve() / ('run-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]); run.mkdir(parents=True)
    try:
        commit = subprocess.run(['git','rev-parse','HEAD'],cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip()
        dirty = bool(subprocess.run(['git','status','--porcelain'],cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip())
    except (OSError, subprocess.SubprocessError): commit, dirty = None, None
    report = {'created_at':datetime.now(timezone.utc).isoformat(),'reference_sha256':digest(REFERENCES),'config_sha256':digest(config_path),'commit':commit,'dirty':dirty,'documents':[],'categories':{}}
    service = UploadIngestion(run/'storage', root=ROOT)
    report['unreadable_region_limit'] = service.max_unreadable_regions
    for ref in references['documents']:
        path = ROOT/ref['path']; entry = {'path':ref['path'],'category':ref['category'],'notes':ref['notes'],'sha256':digest(path),'upload':{},'metrics':{},'tables':{},'details':[]}
        report['documents'].append(entry)
        if entry['sha256'] != ref['sha256']:
            entry['error'] = 'Impronta del PDF diversa dal riferimento'; continue
        try:
            record = service.ingest_document(path)
            entry['ingestion_status'] = record['status']
            entry['upload']['accepted'] = record['status'] in {'completed', 'needs_review'}
            if 'expected_status' in ref:
                ok = record['status'] == ref['expected_status']
                entry['metrics']['expected_status'] = metric(int(ok), 1)
                if not ok: entry['details'].append({'check': 'expected_status', 'expected': ref['expected_status'], 'status': 'failed'})
            if 'unreadable_regions' in ref:
                expected_count = len(ref['unreadable_regions'])
                ok = record.get('unreadable_region_count') == expected_count
                entry['metrics']['unreadable_count'] = metric(int(ok), 1)
                if not ok: entry['details'].append({'check': 'unreadable_count', 'expected': expected_count, 'status': 'failed'})
            if record['status'] == 'rejected':
                if ref.get('expected_status') != 'rejected':
                    entry['error'] = 'Documento rifiutato inatteso'
                if 'unreadable_regions' in ref:
                    count = len(ref['unreadable_regions'])
                    entry['metrics']['unreadable_detection'] = {**metric(0, 0), 'status': 'not_run', 'not_run': count}
                    entry['unreadable_areas'] = {'expected': count, 'recognized': 0, 'missed': 0,
                                                 'not_run': count, 'false_positives': 0}
                    entry['details'].append({'check': 'unreadable_detection', 'status': 'not_run'})
                continue
            entry['upload']['integrity'] = digest(service.storage/record['original_path']) == ref['sha256']
            duplicate = service.ingest_document(path, 'altro-nome.pdf'); entry['upload']['duplicate'] = duplicate['duplicate'] and duplicate['document_id'] == record['document_id']
            if not record.get('artifacts'): entry['error'] = 'Elaborazione fallita'; continue
            pages = json.loads((service.storage/record['artifacts']['pages']).read_text()); chunks = json.loads((service.storage/record['artifacts']['chunks']).read_text())
            result = evaluate(ref,pages,chunks,record['document_id'],config.chunking.max_tokens,encoding)
            entry['metrics'].update(result['metrics']); entry['details'].extend(result['details'])
            entry['tables'] = result['tables']; entry['unreadable_areas'] = result['unreadable_areas']
        except Exception as exc: entry['error'] = f'{type(exc).__name__}: {exc}'
    for category in sorted({d['category'] for d in report['documents']}):
        docs = [d for d in report['documents'] if d['category']==category]; aggregate = {'documents':len(docs),'errors':sum('error' in d for d in docs),'upload':{},'metrics':{},'tables':{},'unreadable_areas':{},'statuses':{}}
        for doc in docs:
            state = doc.get('ingestion_status', 'not_processed')
            aggregate['statuses'][state] = aggregate['statuses'].get(state, 0) + 1
        for key in ('accepted','integrity','duplicate'):
            vals = [d['upload'][key] for d in docs if key in d['upload']]; aggregate['upload'][key] = metric(sum(vals),len(vals))
        for key in sorted({k for d in docs for k in d['metrics']}):
            vals = [d['metrics'][key] for d in docs if key in d['metrics']]; aggregate['metrics'][key] = metric(sum(v['passed'] for v in vals),sum(v['total'] for v in vals)); aggregate['metrics'][key]['not_run'] = sum(v.get('not_run',0) for v in vals)
            if aggregate['metrics'][key]['not_run'] and not aggregate['metrics'][key]['total']: aggregate['metrics'][key]['status'] = 'not_run'
        for key in sorted({k for d in docs for k in d['tables']}): aggregate['tables'][key] = sum(d['tables'].get(key,0) for d in docs)
        for key in sorted({k for d in docs for k in d.get('unreadable_areas', {})}): aggregate['unreadable_areas'][key] = sum(d.get('unreadable_areas', {}).get(key, 0) for d in docs)
        report['categories'][category] = aggregate
    if args.compare:
        previous = json.loads(args.compare.read_text()); report['comparison'] = {'comparable':previous.get('reference_sha256') == report['reference_sha256'] and previous.get('config_sha256') == report['config_sha256'] and previous.get('unreadable_region_limit') == report['unreadable_region_limit'] and [(d['path'],d['sha256']) for d in previous['documents']] == [(d['path'],d['sha256']) for d in report['documents']]}
        if report['comparison']['comparable']: report['comparison']['previous_categories'] = previous['categories']
    complete = all('error' not in d and all(not m.get('not_run', 0) for m in d['metrics'].values())
                   and not d['tables'].get('detection_not_run', 0) for d in report['documents'])
    report['complete'] = complete
    (run/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    baseline = args.output.resolve() / 'baseline.json'
    if complete and not baseline.exists():
        baseline.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    (run/'report.txt').write_text(render_report(report), encoding='utf-8')
    print(f'Report: {run}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
