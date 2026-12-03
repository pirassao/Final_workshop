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
TEXTS = [
    'La biblioteca comunale apre alle nove.',
    'La pratica 004217 scade il 30 aprile. Il pagamento non è anticipato.',
    'Per la domanda: 1. Compilare il modulo. 2. Firmare. 3. Conservare la ricevuta.',
    '| Giorno | Apertura |\n| Lunedì | 09:00 |\n| Martedì | 10:00 |',
    'Città, perché, più: informazioni sull’accessibilità e sull’università.',
    'Ingresso libero.',
    ('Il personale registra la richiesta e verifica i documenti prima di comunicare una data. '
     'La conferma della visita non significa che l’intervento sia stato completato. ') * 8,
    'La tabella originale contiene un valore non verificato: controllare la pagina.',
]


def sample_chunks():
    chunks = []
    for i, text in enumerate(TEXTS, 1):
        review = i == 8
        chunks.append({'chunk_id': f'quality-chunk-{i}', 'document_id': DOCUMENT, 'pages': [i],
                       'text': text, 'usage_contract_version': '1.0',
                       'usage_status': 'review_required' if review else 'usable_with_checks',
                       'needs_review': review, 'reason_codes': ['table_structure_unverified'] if review else [],
                       'warnings': ['Verificare il valore nel documento originale.'] if review else [],
                       'conflicts': []})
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
    parser = argparse.ArgumentParser(description='Verifica tecnica con chunk sintetici e collection temporanea.')
    parser.add_argument('--config', type=Path, default=Path('.env'))
    parser.add_argument('--output', type=Path, default=Path('output/embedding-index-quality'))
    parser.add_argument('--max-chunk-tokens', type=int, default=512)
    parser.add_argument('--max-total-tokens', type=int, default=4000)
    args = parser.parse_args()
    if args.max_chunk_tokens < 1 or args.max_total_tokens < 1:
        parser.error('I limiti token devono essere positivi.')
    try:
        client = EmbeddingClient.from_env_file(args.config)
        config = QdrantConfig.from_env_file(args.config)
    except (EmbeddingError, IndexingError) as exc:
        parser.exit(2, f'Configurazione non valida: {exc}\n')
    store = QdrantStore(config, client.config)
    store.collection = 'quality_test_' + uuid.uuid4().hex
    report = run_check(client, store, sample_chunks(), encoding=tiktoken.get_encoding('cl100k_base'),
                       max_chunk_tokens=args.max_chunk_tokens, max_total_tokens=args.max_total_tokens,
                       batch_size=config.batch_size)
    run = args.output / ('run-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8])
    run.mkdir(parents=True)
    _write_json(run / 'report.json', report)
    (run / 'report.txt').write_text(render(report), encoding='utf-8')
    print(render(report), end='')
    print(f'Report: {run}')
    return 1 if report['errors'] or report['rejected'] or report['cleanup']['status'] == 'unverified' else 0


if __name__ == '__main__':
    raise SystemExit(main())
