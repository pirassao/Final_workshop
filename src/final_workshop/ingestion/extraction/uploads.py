"""Estrazione, OCR e preparazione dei chunk per PDF caricati."""

import unicodedata

import pymupdf
import tiktoken

from final_workshop.ingestion.config import load_config
from final_workshop.ingestion.chunking.text import token_chunks
from final_workshop.ingestion.extraction.ocr_backend import RapidOcrBackend, model_manifest
from final_workshop.ingestion.extraction.upload_tables import process_native_tables


def extract_uploaded_pdf(original, document_id, *, root):
    config = load_config(root / 'config/latentia-document-preparation.json')
    encoding = tiktoken.get_encoding(config.chunking.tokenizer)
    pages, chunks, warnings = [], [], []
    backend = None
    try:
        with pymupdf.open(original) as pdf:
            for page in pdf:
                number = page.number + 1
                native = []
                page_reasons = []
                page_warnings = []
                try:
                    for block in page.get_text('blocks', sort=True):
                        if len(block) > 6 and block[6] != 0:
                            continue
                        text = unicodedata.normalize('NFC', block[4]).strip()
                        if text:
                            native.append({'text': text, 'bbox': list(block[:4]), 'method': 'native'})
                except Exception as exc:
                    page_reasons.append('native_text_extraction_failed')
                    page_warnings.append(f'Pagina {number}: estrazione del testo nativo fallita: {exc}')
                elements = list(native)
                table_candidates = []
                table_chunks = []
                excluded_blocks = set()
                image_results = []
                unreadable = []
                try:
                    table_candidates, table_chunks, excluded_blocks, table_warnings = process_native_tables(
                        page, native, document_id, encoding, config.chunking)
                    page_warnings.extend(table_warnings)
                except Exception as exc:
                    page_warnings.append(f'Pagina {number}: rilevamento tabelle fallito: {exc}')
                    page_reasons.append('table_detection_failed')
                try:
                    images = page.get_image_info(xrefs=True)
                except Exception as exc:
                    images = []
                    page_reasons.append('image_detection_failed')
                    page_warnings.append(f'Pagina {number}: rilevamento immagini fallito: {exc}')
                for idx, info in enumerate(images, 1):
                    rect = pymupdf.Rect(info['bbox']) & page.rect
                    if rect.is_empty:
                        continue
                    try:
                        if backend is None:
                            backend = RapidOcrBackend(root, config, model_manifest(root, config))
                        pix = page.get_pixmap(dpi=config.extractor.render_dpi, clip=rect, alpha=False)
                        result = backend.recognize(pix.tobytes('png'))
                        image_results.append({'bbox': list(rect), 'ocr_response': result})
                        texts, boxes, scores = result['txts'], result['boxes'], result['scores']
                        if not (len(texts) == len(boxes) == len(scores)):
                            raise ValueError('Risposta OCR incompleta')
                        if not any(str(text).strip() for text in texts):
                            page_warnings.append(f'Pagina {number}, immagine {idx}: nessun testo OCR; contenuto visivo non interpretato.')
                            page_reasons.append('image_text_unverified')
                            unreadable.append({'bbox': list(rect), 'reason': 'image_text_unverified'})
                        scale_x, scale_y = rect.width / pix.width, rect.height / pix.height
                        for text, box, score in zip(texts, boxes, scores):
                            xs, ys = [p[0] for p in box], [p[1] for p in box]
                            bbox = pymupdf.Rect(rect.x0 + min(xs)*scale_x, rect.y0 + min(ys)*scale_y,
                                                rect.x0 + max(xs)*scale_x, rect.y0 + max(ys)*scale_y)
                            # Solo sovrapposizioni geometriche e testuali sono duplicati certi.
                            normalized = ' '.join(text.casefold().split())
                            duplicate = any(normalized and normalized in ' '.join(n['text'].casefold().split())
                                            and not (bbox & pymupdf.Rect(n['bbox'])).is_empty for n in native)
                            if text.strip() and not duplicate:
                                elements.append({'text': unicodedata.normalize('NFC', text).strip(),
                                                 'bbox': list(bbox), 'method': 'ocr', 'confidence': score})
                            if score < config.ocr.review_threshold:
                                page_warnings.append(f'Pagina {number}, immagine {idx}: OCR con confidenza bassa.')
                                page_reasons.append('ocr_low_confidence')
                    except Exception as exc:
                        page_warnings.append(f'Pagina {number}, immagine {idx}: OCR fallito: {exc}')
                        page_reasons.append('ocr_failed')
                        unreadable.append({'bbox': list(rect), 'reason': 'ocr_failed'})
                if not elements:
                    page_warnings.append(f'Pagina {number}: nessun testo estratto; verificare la pagina.')
                    page_reasons.append('no_usable_text')
                    if not unreadable:
                        unreadable.append({'bbox': list(page.rect), 'reason': 'no_usable_text'})
                page_reasons = list(dict.fromkeys(page_reasons))
                elements.sort(key=lambda e: (e['bbox'][1], e['bbox'][0]))
                recorded_reasons = list(page_reasons)
                if any(t['status'] == 'needs_review' for t in table_candidates):
                    recorded_reasons.append('table_structure_unverified')
                if any(t.get('conflicts') for t in table_candidates):
                    recorded_reasons.append('table_value_conflict')
                pages.append({'page': number, 'elements': elements, 'tables': table_candidates,
                              'images': image_results, 'unreadable_regions': unreadable, 'warnings': page_warnings,
                              'reason_codes': recorded_reasons})
                warnings.extend(page_warnings)
                # Chunk separati per pagina per mantenere una citazione precisa.
                excluded_ids = {id(native[i]) for i in excluded_blocks}
                uncertain_tables = [t for t in table_candidates if t['status'] == 'needs_review']
                segments = []
                for element in elements:
                    ids = tuple(t['table_id'] for t in uncertain_tables
                                if not (pymupdf.Rect(element['bbox']) & pymupdf.Rect(t['bbox'])).is_empty)
                    if id(element) in excluded_ids and not ids:
                        continue
                    kind = 'unstructured_table' if ids else 'text'
                    key = (kind, ids)
                    if not segments or segments[-1][0] != key:
                        segments.append((key, []))
                    segments[-1][1].append(element['text'])
                for (kind, ids), texts in segments:
                    reasons = list(page_reasons)
                    if ids:
                        reasons.append('table_structure_unverified')
                    messages = list(page_warnings) if page_reasons else []
                    if ids:
                        messages.append('Associazione tra righe, colonne e valori non verificabile: controllare il PDF originale.')
                    for chunk_text in token_chunks('\n\n'.join(texts), encoding, config.chunking):
                        chunks.append({'chunk_id': f'{document_id}-p{number}-{len(chunks)+1}',
                                       'document_id': document_id, 'pages': [number], 'text': chunk_text,
                                       'type': kind, 'table_ids': list(ids),
                                       'usage_contract_version': '1.0',
                                       'usage_status': 'review_required' if reasons else 'usable_with_checks',
                                       'reason_codes': reasons, 'warnings': messages,
                                       'needs_review': bool(reasons)})
                for chunk in table_chunks:
                    if page_reasons:
                        chunk['usage_status'] = 'review_required'
                        chunk['needs_review'] = True
                        chunk['reason_codes'] = list(dict.fromkeys(chunk['reason_codes'] + page_reasons))
                        chunk['warnings'].extend(page_warnings)
                    chunk['chunk_id'] = f'{document_id}-p{number}-{len(chunks)+1}'
                    chunks.append(chunk)
        if not chunks:
            warnings.append('Nessun chunk prodotto: documento non utilizzabile per la ricerca.')
        return pages, chunks, warnings
    finally:
        if backend:
            backend.close()
