"""Conservative native-table extraction and row-preserving upload chunks."""

import re

import pymupdf

from final_workshop.ingestion.extraction.extract_tables import markdown_cell


def _words(value):
    return re.findall(r'\S+', value or '')


def _inside(inner, outer, tolerance=0.5):
    a, b = pymupdf.Rect(inner), pymupdf.Rect(outer)
    return (a.x0 >= b.x0 - tolerance and a.y0 >= b.y0 - tolerance
            and a.x1 <= b.x1 + tolerance and a.y1 <= b.y1 + tolerance)


def _line(values):
    return '| ' + ' | '.join(markdown_cell(value or '') for value in values) + ' |'


def _classify_candidate(page, table, strategy, native, words):
    """Record conservative evidence; never infer that ambiguity is a valid table."""
    bbox = pymupdf.Rect(table.bbox)
    separators = [d for d in page.get_drawings()
                  if d['rect'].width >= bbox.width * .75 and d['rect'].height <= 2
                  and bbox.y0 - 25 <= d['rect'].y0 <= bbox.y1 + 25]
    region_words = [w for w in words if not (pymupdf.Rect(w[:4]) & bbox).is_empty]
    boundaries = sorted({cell[0] for row in table.rows for cell in row.cells if cell})
    cut_words = sum(any(w[0] + 1 < x < w[2] - 1 for x in boundaries)
                    for w in region_words)
    blocks = [b for b in native if not (pymupdf.Rect(b['bbox']) & bbox).is_empty]
    list_blocks = sum(bool(re.match(r'^\s*(?:[•·●▪◦*-]|\d+[.)])\s*(?:\n|\s)', b['text']))
                      for b in blocks)
    long_blocks = sum(len(b['text'].strip()) >= 45 for b in blocks)
    rows = [r for r in table.extract() if any((v or '').strip() for v in r)]
    populated_rows = sum(sum(bool((v or '').strip()) for v in row) >= 2 for row in rows)
    signals = {'separator_count': len(separators), 'word_count': len(region_words),
               'words_cut_by_column_boundaries': cut_words,
               'list_marker_blocks': list_blocks, 'long_text_blocks': long_blocks,
               'populated_rows': populated_rows,
               'nonempty_rows': len(rows)}
    if strategy != 'text' or len(separators) >= 3:
        return 'table_candidate', signals, 'Griglia o separatori sufficienti per analizzare la tabella.'
    if list_blocks >= 3:
        return 'ordinary_text', signals, 'Più blocchi iniziano con marcatori di elenco; separatori insufficienti.'
    if long_blocks >= 3 and cut_words >= 3 and cut_words / max(len(region_words), 1) >= .08:
        return 'ordinary_text', signals, 'I confini delle colonne candidate tagliano ripetutamente parole native; separatori insufficienti.'
    return 'table_candidate', signals, 'Allineamento potenzialmente tabellare: struttura da verificare.'


def process_native_tables(page, native, document_id, encoding, config):
    """Return candidates, structured chunks, indices of safely represented blocks, warnings."""
    number = page.number + 1
    candidates, output, excluded, warnings = [], [], set(), []
    words = page.get_text('words', sort=True)
    line_tables = list(page.find_tables().tables)
    text_tables = list(page.find_tables(strategy='text').tables)
    selected = [(table, 'lines') for table in line_tables]
    conflicts = {}
    structural_conflicts = set()
    alternatives = {}
    for candidate in text_tables:
        intersecting = [(i, table) for i, table in enumerate(line_tables)
                        if not (pymupdf.Rect(candidate.bbox) & pymupdf.Rect(table.bbox)).is_empty]
        if intersecting:
            for i, table in intersecting:
                # Ignore broad text candidates including content outside the lined table.
                if _inside(candidate.bbox, table.bbox, tolerance=4):
                    cleaned = [r for r in candidate.extract() if any((v or '').strip() for v in r)]
                    line_rows = table.extract()
                    if cleaned != line_rows:
                        alternatives.setdefault(i, []).append({'strategy': 'text', 'bbox': list(candidate.bbox),
                                                              'raw_rows': candidate.extract()})
                        text_rows = [row for row, values in zip(candidate.rows, candidate.extract())
                                     if any((v or '').strip() for v in values)]
                        if (len(cleaned) != len(line_rows) or
                                any(len(a) != len(b) for a, b in zip(cleaned, line_rows))):
                            structural_conflicts.add(i)
                            continue
                        differences = []
                        for r, (line_row, text_row) in enumerate(zip(line_rows, cleaned)):
                            for c, (line_value, text_value) in enumerate(zip(line_row, text_row)):
                                if line_value == text_value:
                                    continue
                                line_cell = table.rows[r].cells[c]
                                text_cell = text_rows[r].cells[c]
                                if not line_cell or not text_cell or not pymupdf.Rect(line_cell).contains(
                                        (pymupdf.Rect(text_cell).tl + pymupdf.Rect(text_cell).br) / 2):
                                    structural_conflicts.add(i)
                                    continue
                                differences.append({'row': r, 'column': c, 'page': number,
                                                    'bbox': list(line_cell), 'line_value': line_value,
                                                    'text_value': text_value,
                                                    'decision': 'unresolved',
                                                    'warning': 'Rilevamenti discordanti: controllare il PDF originale.'})
                        conflicts.setdefault(i, []).extend(differences)
                else:
                    alternatives.setdefault(i, []).append({
                        'strategy': 'text', 'bbox': list(candidate.bbox),
                        'raw_rows': candidate.extract(),
                        'disposition': 'overlapping_broad_candidate_not_compared'})
            continue
        selected.append((candidate, 'text'))
    images = [pymupdf.Rect(info['bbox']) for info in page.get_image_info(xrefs=True)]
    for index, (table, strategy) in enumerate(selected, 1):
        table_id = f'{document_id}-p{number}-table{index}'
        bbox = list(table.bbox)
        reasons = []
        raw_rows = table.extract()
        raw_cells = [list(row.cells) for row in table.rows]
        retained = list(range(len(raw_rows)))
        if strategy == 'text':
            retained = [i for i, row in enumerate(raw_rows)
                        if any((value or '').strip() for value in row)
                        or any(cell and any(pymupdf.Rect(cell).contains(
                            (pymupdf.Rect(w[:4]).tl + pymupdf.Rect(w[:4]).br) / 2)
                            for w in words) for cell in raw_cells[i])]
        rows = [raw_rows[i] for i in retained]
        cell_rows = [raw_cells[i] for i in retained if i < len(raw_cells)]
        table_record = {'table_id': table_id, 'page': number, 'bbox': bbox,
                        'rows': rows, 'cells': [], 'headers': None, 'notes': [],
                        'raw_rows': raw_rows, 'raw_cells': raw_cells, 'strategy': strategy,
                        'raw_text': '', 'status': 'needs_review', 'warnings': reasons,
                        'alternative_detections': alternatives.get(index - 1, []) if strategy == 'lines' else [],
                        'conflicts': conflicts.get(index - 1, []) if strategy == 'lines' else []}
        candidates.append(table_record)
        classification, signals, explanation = _classify_candidate(page, table, strategy, native, words)
        table_record.update(classification=classification, classification_signals=signals,
                            classification_reason=explanation)
        if classification == 'ordinary_text':
            table_record['status'] = 'ordinary_text'
            table_record['raw_text'] = '\n'.join(b['text'] for b in native
                if not (pymupdf.Rect(b['bbox']) & pymupdf.Rect(bbox)).is_empty)
            continue
        if strategy == 'lines' and index - 1 in structural_conflicts:
            reasons.append('Rilevamenti sovrapposti con strutture discordanti.')
        if strategy == 'text':
            # Horizontal separators provide evidence beyond mere column alignment.
            separators = [d for d in page.get_drawings()
                          if d['rect'].width >= pymupdf.Rect(bbox).width * .75
                          and d['rect'].height <= 2
                          and bbox[1] - 25 <= d['rect'].y0 <= bbox[3] + 25]
            if len(separators) < 3:
                reasons.append('Allineamento testuale senza sufficienti separatori di tabella.')
        if (len(rows) < 2 or not rows[0] or len(rows[0]) < 2 or
                len(cell_rows) != len(rows) or
                any(len(row) != len(rows[0]) for row in rows) or
                any(len(row) != len(rows[0]) for row in cell_rows)):
            reasons.append('Griglia o righe non rettangolari.')
        if any(cell is None for row in cell_rows for cell in row):
            reasons.append('Celle unite o geometria mancante.')
        # Header detection is a candidate, not a proof of semantics.
        header = list(table.header.names or [])
        if (table.header.external or not rows or len(header) != len(rows[0]) or
                any(not str(x or '').strip() for x in header) or
                [_words(str(x or '')) for x in header] != [_words(str(x or '')) for x in rows[0]]):
            reasons.append('Intestazione non identificata in modo coerente.')
        else:
            table_record['headers'] = header
        text_blocks = []
        for block_index, block in enumerate(native):
            rect = pymupdf.Rect(block['bbox'])
            intersection = rect & pymupdf.Rect(bbox)
            if intersection.is_empty:
                continue
            if not _inside(rect, bbox, tolerance=4 if strategy == 'text' else .5):
                reasons.append('Blocco testuale parzialmente sovrapposto alla tabella.')
            else:
                text_blocks.append(block_index)
        table_record['raw_text'] = '\n'.join(native[i]['text'] for i in text_blocks)
        assigned_words = {}
        for w in words:
            rect = pymupdf.Rect(w[:4])
            if (rect & pymupdf.Rect(bbox)).is_empty:
                continue
            matches = [(r, c) for r, cells in enumerate(cell_rows)
                       for c, cell in enumerate(cells) if cell and (
                           pymupdf.Rect(cell).contains((rect.tl + rect.br) / 2)
                           if strategy == 'text' else _inside(rect, cell))]
            if len(matches) != 1:
                reasons.append('Testo non assegnato univocamente a una cella.')
            else:
                assigned_words.setdefault(matches[0], []).append(w[4])
        for r, cells in enumerate(cell_rows):
            for c, cell in enumerate(cells):
                value = rows[r][c] if r < len(rows) and c < len(rows[r]) else None
                assigned = assigned_words.get((r, c), [])
                table_record['cells'].append({'row': r, 'column': c, 'bbox': list(cell) if cell else None,
                                              'row_id': f'{table_id}-r{r + 1}',
                                              'raw_row': retained[r],
                                              'page': number, 'value': value, 'source_words': assigned})
                if _words(value) != assigned:
                    reasons.append('Testo della cella non coerente con le parole assegnate.')
                for conflict in table_record['conflicts']:
                    if conflict['row'] == r and conflict['column'] == c:
                        conflict['source_words'] = assigned
                        conflict['row_id'] = f'{table_id}-r{r + 1}'
                        if any(not (pymupdf.Rect(cell) & image).is_empty for image in images):
                            reasons.append('Cella con conflitto sovrapposta a immagine: verificare.')
                if cell and not (value or '').strip():
                    if any(not (pymupdf.Rect(cell) & image).is_empty for image in images):
                        reasons.append('Cella vuota sovrapposta a immagine: verificare.')
                    elif value is None:
                        reasons.append('Cella non leggibile: verificare.')
        # Only attach an explicit, immediately adjacent note. Other nearby text is not assumed to be a note.
        for block in native:
            box = pymupdf.Rect(block['bbox'])
            if (0 <= box.y0 - bbox[3] <= 24 and box.x0 < bbox[2] and box.x1 > bbox[0]
                    and re.match(r'^\s*(note|nota)\s*[:\-]', block['text'], re.I)):
                table_record['notes'].append({'text': block['text'], 'page': number, 'bbox': block['bbox']})
        if set(text_blocks) & excluded:
            reasons.append('Testo associato a più tabelle candidate.')
        if not text_blocks:
            reasons.append('Nessun blocco nativo attribuibile alla tabella.')
        table_record['warnings'] = list(dict.fromkeys(reasons))
        if not table_record['warnings']:
            fixed = [_line(header), _line(['---'] * len(header))]
            fixed += [n['text'] for n in table_record['notes']]
            prefix = '\n'.join(fixed)
            body_rows = rows[1:]
            groups, pending = [], []
            for row_index, row in enumerate(body_rows, 1):
                rendered = _line(row)
                if len(encoding.encode(prefix + '\n' + rendered, disallowed_special=())) > config.max_tokens:
                    table_record['warnings'].append(f'Riga {row_index + 1} oltre il limite di token; nessun troncamento.')
                    break
                candidate = prefix + '\n' + '\n'.join(_line(item[1]) for item in pending + [(row_index, row)])
                is_conflicted = lambda idx: any(conflict['row'] in (0, idx)
                                                 for conflict in table_record['conflicts'])
                if pending and (is_conflicted(pending[-1][0]) != is_conflicted(row_index) or
                                len(encoding.encode(candidate, disallowed_special=())) > config.target_tokens):
                    groups.append(pending)
                    pending = []
                pending.append((row_index, row))
            if pending:
                groups.append(pending)
            if not table_record['warnings']:
                for conflict in table_record['conflicts']:
                    conflict['decision'] = 'line_value_supported_by_native_words'
                for group in groups:
                    row_ids = [f'{table_id}-r{i + 1}' for i, _ in group]
                    chunk_conflicts = [conflict for conflict in table_record['conflicts']
                                       if conflict['row'] == 0 or conflict['row_id'] in row_ids]
                    output.append({'document_id': document_id, 'pages': [number], 'type': 'table',
                                   'table_id': table_id, 'row_ids': row_ids,
                                   'usage_contract_version': '1.0',
                                   'usage_status': 'review_required' if chunk_conflicts else 'usable_with_checks',
                                   'reason_codes': ['table_value_conflict'] if chunk_conflicts else [],
                                   'needs_review': bool(chunk_conflicts),
                                   'warnings': ['Rilevamenti discordanti: verificare le celle nel PDF originale.']
                                   if chunk_conflicts else [], 'conflicts': chunk_conflicts,
                                   'text': prefix + '\n' + '\n'.join(_line(row) for _, row in group)})
                excluded.update(text_blocks)
                table_record['status'] = 'structured'
        if table_record['warnings']:
            warnings.append(f"Pagina {number}, tabella {index}: " + ' '.join(table_record['warnings']))
        else:
            warnings.append(f'Pagina {number}, tabella {index}: struttura automatica non certificata; verificare intestazioni, celle e note.')
        if table_record['conflicts']:
            warnings.append(f'Pagina {number}, tabella {index}: rilevamenti discordanti; verificare le celle nel PDF originale.')
    return candidates, output, excluded, warnings
