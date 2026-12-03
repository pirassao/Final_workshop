"""Ricerca sui documenti indicizzati nella configurazione corrente."""


class DocumentSearch:
    def __init__(self, indexer):
        self.indexer = indexer

    def search(self, query, limit=5):
        indexer = self.indexer
        vector = indexer.embedding_client.embed([query])[0]
        # Il lock è condiviso con la sostituzione dei punti nell'indice.
        with indexer.ingestion._lock():
            records = indexer.ingestion._read()['documents']
            ids = [r['document_id'] for r in records
                   if indexer.is_indexed_for_current_configuration(r)]
            names = {r['document_id']: r.get('original_filename') or 'Document' for r in records
                     if r['document_id'] in ids}
            points = indexer.store.search(vector, ids, limit)
            return [{**point, 'payload': {**point.get('payload', {}),
                    'document_name': names.get(point.get('payload', {}).get('document_id'), 'Document')}}
                    for point in points]
