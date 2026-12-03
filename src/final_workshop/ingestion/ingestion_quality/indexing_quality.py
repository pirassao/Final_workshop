"""Controllo tecnico di embedding e Qdrant con soli dati sintetici."""
from __future__ import annotations

import argparse
import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path

import tiktoken

from final_workshop.clients.embeddings import EmbeddingClient, EmbeddingError
from final_workshop.ingestion.embedding.batches import embed_chunks
from final_workshop.ingestion.indexing.qdrant import IndexingError, QdrantConfig, QdrantStore
from final_workshop.ingestion.uploads import _write_json, chunk_usage

DOCUMENT = 'quality-synthetic-document'
CHUNKS_PATH = (Path(__file__).resolve().parents[4] /
               'StdForQuality_RAG/documents/embedding_indexing/chunks.json')


def sample_chunks():
    data = json.loads(CHUNKS_PATH.read_text(encoding='utf-8'))
    chunks = data.get('chunks')
    if data.get('schema_version') != '1.0' or not isinstance(chunks, list) or not chunks:
        raise ValueError('File dei chunk sintetici non valido.')
    if any(not isinstance(c, dict) or c.get('document_id') != DOCUMENT or
           chunk_usage(c) == 'unknown' or not isinstance(c.get('text'), str) or not c['text'].strip()
           for c in chunks):
        raise ValueError('Chunk sintetici non validi.')
    return chunks


def prepare(chunks, encoding, max_chunk_tokens, max_total_tokens):
    valid, rejected = [], []
    for chunk in chunks:
        text = chunk.get('text')
        if not isinstance(text, str) or not text.strip():
            rejected.append({'chunk_id': chunk.get('chunk_id'), 'reason': 'testo vuoto'}); continue
        count = len(encoding.encode(text))
        if count > max_chunk_tokens:
            rejected.append({'chunk_id': chunk.get('chunk_id'), 'reason': 'limite token per chunk superato', 'tokens': count}); continue
        valid.append((chunk, count))
    total = sum(n for _, n in valid)
    return valid, rejected, total, total <= max_total_tokens


def points_for(embedded):
    points = []
    for chunk, vector in embedded:
        payload = dict(chunk)
        payload['usage_status'] = chunk_usage(chunk)
        points.append({'id': str(uuid.uuid5(uuid.NAMESPACE_URL, f"{DOCUMENT}:{chunk['chunk_id']}")),
                       'vector': vector, 'payload': payload})
    return points


def fetch_points(store):
    points, offset = [], None
    while True:
        body = {'limit': 100, 'with_payload': True, 'with_vector': True}
        if offset is not None:
            body['offset'] = offset
        page = store._request('POST', store._base + '/points/scroll', body)
        if not isinstance(page, dict) or not isinstance(page.get('points'), list):
            raise IndexingError('Risposta di lettura punti non valida.')
        points.extend(page['points'])
        offset = page.get('next_page_offset')
        if offset is None:
            return points


def verify_points(store, expected):
    actual = fetch_points(store)
    by_id = {str(p['id']): p for p in actual}
    if len(actual) != len(expected) or len(by_id) != len(expected):
        raise IndexingError('Numero di punti o identificativi non corrispondenti.')
    for point in expected:
        saved = by_id.get(point['id'])
        if saved is None or saved.get('payload') != point['payload']:
            raise IndexingError('Testo, provenienza o avvisi salvati non corrispondono.')
        vector = saved.get('vector')
        if not isinstance(vector, list) or len(vector) != len(point['vector']) or not all(type(v) in (float, int) and math.isfinite(v) for v in vector):
            raise IndexingError('Vettore salvato non valido.')
        # Qdrant normalizza i vettori cosine: confrontiamo la direzione, non la lunghezza.
        original = point['vector']
        original_norm = math.sqrt(sum(x * x for x in original))
        saved_norm = math.sqrt(sum(x * x for x in vector))
        if not original_norm or not saved_norm or any(abs(a / original_norm - b / saved_norm) > 1e-5 for a, b in zip(original, vector)):
            raise IndexingError('Il vettore salvato non corrisponde al chunk inviato.')
    return len(actual)


def run_check(client, store, chunks, *, encoding, max_chunk_tokens, max_total_tokens, batch_size):
    valid, rejected, total, within_budget = prepare(chunks, encoding, max_chunk_tokens, max_total_tokens)
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'model': client.config.model,
              'dimensions': client.config.dimensions, 'collection': store.collection,
              'received': len(chunks), 'rejected': rejected, 'eligible': len(valid), 'estimated_tokens': total,
              'max_chunk_tokens': max_chunk_tokens, 'max_total_tokens': max_total_tokens,
              'embedding': {'status': 'not_run'}, 'indexing': {'status': 'not_run'},
              'cleanup': {'status': 'not_needed'}, 'errors': []}
    print(f"Chunk validi: {len(valid)}/{len(chunks)}; token stimati ({encoding.name}): {total}; limite totale: {max_total_tokens}", flush=True)
    if not valid or not within_budget:
        report['errors'].append('Nessun chunk valido o limite totale di token superato: nessuna chiamata effettuata.')
        return report
    attempted_create = False
    try:
        embedded = embed_chunks([c for c, _ in valid], client, batch_size=batch_size)
        # Il client reale convalida i vettori; controlliamo anche client alternativi/test.
        if any(len(v) != client.config.dimensions or not all(type(x) in (float, int) and math.isfinite(x) for x in v) for _, v in embedded):
            raise ValueError('Vettore embedding non valido.')
        report['embedding'] = {'status': 'passed', 'vectors': len(embedded)}
        points = points_for(embedded)
        if store._request('GET', store._base, allow_missing=True) is not None:
            raise IndexingError('La collection temporanea esiste già; nessuna modifica effettuata.')
        # Un timeout durante la creazione può lasciare la collection sul server.
        attempted_create = True
        created = store._request('PUT', store._base, {'vectors': {'size': store.dimensions, 'distance': 'Cosine'}})
        if created is not True:
            raise IndexingError('Creazione della collection non confermata.')
        store.ensure_collection()
        store.replace_document(DOCUMENT, points)
        inserted = verify_points(store, points)
        store.replace_document(DOCUMENT, points)
        repeated = verify_points(store, points)
        reduced = points[:-1]
        store.replace_document(DOCUMENT, reduced)
        replaced = verify_points(store, reduced)
        report['indexing'] = {'status': 'passed', 'saved': inserted, 'after_repeat': repeated,
                              'after_replacement': replaced, 'payload_verified': True}
    except Exception as exc:
        stage = 'indexing' if report['embedding']['status'] == 'passed' else 'embedding'
        report[stage] = {'status': 'failed'}
        # Soltanto eccezioni note, prodotte dai nostri client, contengono messaggi sicuri.
        message = str(exc) if isinstance(exc, (EmbeddingError, IndexingError)) else type(exc).__name__
        report['errors'].append(f'{stage}: {message}')
    finally:
        if attempted_create:
            try:
                deleted = store._request('DELETE', store._base)
                if deleted is not True or store._request('GET', store._base, allow_missing=True) is not None:
                    raise IndexingError('Eliminazione non confermata.')
                report['cleanup'] = {'status': 'passed'}
            except Exception:
                report['cleanup'] = {'status': 'unverified', 'collection': store.collection}
                report['errors'].append('Pulizia non verificata: controllare la collection temporanea indicata.')
    return report


def render(report):
    lines = ['CONTROLLO TECNICO EMBEDDING E INDICIZZAZIONE', '=' * 50,
             f"Data (UTC): {report['created_at']}", f"Modello: {report['model']} ({report['dimensions']} dimensioni)",
             f"Chunk: {report['received']} ricevuti, {len(report['rejected'])} rifiutati, {report['eligible']} validi",
             f"Token stimati: {report['estimated_tokens']} (limite totale: {report['max_total_tokens']})",
             f"Embedding: {report['embedding']['status']}", f"Indicizzazione: {report['indexing']['status']}",
             f"Pulizia collection: {report['cleanup']['status']}"]
    if report['indexing']['status'] == 'passed':
        lines.append(f"Punti salvati: {report['indexing']['saved']}; dopo reinserimento: {report['indexing']['after_repeat']}; dopo sostituzione: {report['indexing']['after_replacement']}")
        lines.append('Testo, provenienza e avvisi verificati.')
    for item in report['rejected']:
        lines.append(f"Chunk rifiutato {item['chunk_id']}: {item['reason']}")
    for error in report['errors']:
        lines.append('Errore: ' + error)
    if report['cleanup']['status'] == 'unverified':
        lines.append('Collection da controllare: ' + report['collection'])
    return '\n'.join(lines) + '\n'


def main():
    # All quality CLI entry points produce the same combined, isolated run.
    from final_workshop.ingestion.ingestion_quality.upload_quality import main as combined_main
    return combined_main()


if __name__ == '__main__':
    raise SystemExit(main())
