"""Benchmark annotato del retriever reale, su una collection di prova isolata."""
import json
from pathlib import Path

from final_workshop.ingestion.embedding.batches import embed_chunks
from final_workshop.ingestion.ingestion_quality.indexing_quality import DOCUMENT, points_for, sample_chunks
from final_workshop.retrieval.policy import QdrantPolicyRetriever

ROOT = Path(__file__).resolve().parents[4]
QUESTIONS = ROOT / 'StdForQuality_RAG/quality/retrieval_questions.json'


def norm(value):
    return ' '.join(value.split()).casefold()


class ScopedSearch:
    def __init__(self, indexer, ids):
        self.indexer, self.ids = indexer, ids

    def search(self, query, limit=5):
        vector = self.indexer.embedding_client.embed([query])[0]
        return self.indexer.store.search(vector, self.ids, limit)


def score(expected, returned, k=5):
    relevant = set(expected)
    found = set()
    ranks = []
    for i, chunk_id in enumerate(returned[:k], 1):
        if chunk_id in relevant and chunk_id not in found:
            found.add(chunk_id)
            ranks.append(i)
    return {'hit_at_5': float(bool(found)), 'recall_at_5': len(found) / len(relevant),
            'mrr_at_5': 1 / min(ranks) if ranks else 0., 'precision_at_5': len(found) / k}


def evaluate(indexer, documents, min_score=0.50):
    questions = json.loads(QUESTIONS.read_text(encoding='utf-8'))['questions']
    report = {'questions': [], 'aggregates': {}, 'prepared_indexing': 'not_run', 'similarity_threshold': min_score}
    prepared = sample_chunks()
    prepared_ok = False
    if indexer:
        try:
            embedded = embed_chunks(prepared, indexer.embedding_client, batch_size=indexer.batch_size)
            indexer.store.ensure_collection()
            points = points_for(embedded)
            indexer.store.replace_document(DOCUMENT, points)
            reread = indexer.store.search(embedded[0][1], [DOCUMENT], len(points))
            if {p['payload']['chunk_id']: p['payload'] for p in reread} != {p['payload']['chunk_id']: p['payload'] for p in points}:
                raise ValueError('Payload dei chunk preparati non corrispondenti')
            prepared_ok = True
            report['prepared_indexing'] = 'passed'
        except Exception as exc:
            report['prepared_indexing'] = 'failed: ' + type(exc).__name__
    pdf_ids = [d['document_id'] for d in documents.values() if d['indexed']]
    for q in questions:
        entry = {'id': q['id'], 'question': q['question'], 'source': q['source'],
                 'category': q['category'], 'status': 'not_run', 'returned': []}
        report['questions'].append(entry)
        if not indexer or (q['source'] == 'prepared' and not prepared_ok):
            entry['reason'] = 'Qdrant di test o embedding non disponibili'; continue
        ids = [DOCUMENT] if q['source'] == 'prepared' else pdf_ids
        expected = []
        if q['source'] == 'prepared':
            expected = q.get('chunk_ids', [])
        else:
            for ref in q.get('references', []):
                document = documents.get(ref['path'])
                if document and document['indexed']:
                    expected.extend(c['chunk_id'] for c in document['chunks']
                                    if ref['page'] in c['pages'] and norm(ref['contains']) in norm(c['text']))
                if not document or not document['indexed'] or not any(
                    ref['page'] in c['pages'] and norm(ref['contains']) in norm(c['text']) for c in document['chunks']
                ):
                    entry['reason'] = 'Chunk di riferimento non disponibile o non indicizzato'; break
            if entry.get('reason'):
                continue
        try:
            chunks = QdrantPolicyRetriever(ScopedSearch(indexer, ids), min_score=min_score).search(q['question'], top_k=5)
            entry['returned'] = [{'chunk_id': c.chunk_id, 'document_id': c.document_id, 'pages': c.pages,
                                  'score': c.score, 'usage_status': c.usage_status, 'reason_codes': c.reason_codes,
                                  'warnings': c.warnings} for c in chunks]
            if not expected:
                entry.update(status='unanswerable', reason='Nessuna fonte annotata: numero di candidati, non misura di astensione dell’agente')
                continue
            entry['expected_chunk_ids'] = sorted(set(expected))
            entry['metrics'] = score(expected, [c.chunk_id for c in chunks])
            if q.get('review_required'):
                relevant = [c for c in chunks if c.chunk_id in expected]
                entry['uncertainty_preserved'] = (all(c.usage_status == 'review_required' and c.reason_codes and c.warnings
                                                        for c in relevant) if relevant else None)
            entry['status'] = 'measured'
        except Exception as exc:
            entry['reason'] = 'Ricerca non riuscita: ' + type(exc).__name__
    for key in sorted({(x['source'], x['category']) for x in report['questions']}):
        rows = [x for x in report['questions'] if (x['source'], x['category']) == key]
        measured = [x for x in rows if x['status'] == 'measured']
        metrics = {name: round(sum(x['metrics'][name] for x in measured) / len(measured), 4)
                   for name in ('hit_at_5', 'recall_at_5', 'mrr_at_5', 'precision_at_5')} if measured else {}
        reviews = [x['uncertainty_preserved'] for x in measured if x.get('uncertainty_preserved') is not None]
        report['aggregates']['/'.join(key)] = {'measured': len(measured), 'not_run': sum(x['status'] == 'not_run' for x in rows),
                                               'unanswerable': sum(x['status'] == 'unanswerable' for x in rows),
                                               'metrics': metrics, 'uncertainty_passed': sum(reviews),
                                               'uncertainty_total': len(reviews)}
    return report
