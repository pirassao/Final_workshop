"""Indice vettoriale locale persistente, pensato per piccoli corpus di prova."""

import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from .qdrant import IndexingError


class LocalVectorStore:
    def __init__(self, path, collection, dimensions):
        self.path = Path(path)
        self.collection = 'local_' + collection
        self.dimensions = dimensions

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(self.path, timeout=30)

    def ensure_collection(self):
        with closing(self._connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS points (collection TEXT NOT NULL, '
                       'document_id TEXT NOT NULL, point_id TEXT NOT NULL, '
                       'vector TEXT NOT NULL, payload TEXT NOT NULL, '
                       'PRIMARY KEY (collection, point_id))')

    def replace_document(self, document_id, points):
        with closing(self._connect()) as db, db:
            db.execute('DELETE FROM points WHERE collection = ? AND document_id = ?',
                       (self.collection, document_id))
            for point in points:
                if (len(point['vector']) != self.dimensions
                        or point['payload'].get('document_id') != document_id):
                    raise IndexingError('Punto locale non valido.')
                db.execute('INSERT INTO points VALUES (?, ?, ?, ?, ?)',
                           (self.collection, document_id, point['id'],
                            json.dumps(point['vector'], allow_nan=False),
                            json.dumps(point['payload'], ensure_ascii=False, allow_nan=False)))

    def delete_document(self, document_id):
        if not self.path.exists():
            return
        with closing(self._connect()) as db, db:
            db.execute('DELETE FROM points WHERE collection = ? AND document_id = ?',
                       (self.collection, document_id))

    def search(self, vector, document_ids, limit):
        if not document_ids or not self.path.exists():
            return []
        if len(vector) != self.dimensions:
            raise IndexingError('Dimensione del vettore di ricerca non valida.')
        query_norm = math.sqrt(sum(x * x for x in vector))
        if not query_norm:
            return []
        allowed = set(document_ids)
        with closing(self._connect()) as db:
            rows = db.execute('SELECT document_id, vector, payload FROM points WHERE collection = ?',
                              (self.collection,)).fetchall()
        results = []
        for document_id, raw_vector, raw_payload in rows:
            if document_id not in allowed:
                continue
            item = json.loads(raw_vector)
            if len(item) != self.dimensions:
                raise IndexingError('Indice locale incompatibile.')
            norm = math.sqrt(sum(x * x for x in item))
            if norm:
                score = sum(a * b for a, b in zip(vector, item)) / (query_norm * norm)
                results.append({'payload': json.loads(raw_payload), 'score': score})
        return sorted(results, key=lambda result: result['score'], reverse=True)[:limit]
