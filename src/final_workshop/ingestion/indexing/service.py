"""Indicizzazione esplicita dei chunk prodotti dagli upload."""

import argparse
import json
import uuid
from pathlib import Path

from final_workshop.clients.embeddings import EmbeddingClient, EmbeddingError
from final_workshop.ingestion.embedding.batches import embed_chunks
from final_workshop.ingestion.indexing.qdrant import IndexingError, QdrantConfig, QdrantStore
from final_workshop.ingestion.indexing.local import LocalVectorStore
from final_workshop.ingestion.uploads import UploadIngestion, _now, _write_json, chunk_usage
from final_workshop.ingestion.reviews import manual_chunks, regions_for
from dotenv import dotenv_values


class DocumentIndexer:
    """Coordina embedding e Qdrant; nessuna chiamata viene fatta durante l'estrazione."""

    def __init__(self, ingestion, embedding_client, store, *, batch_size=32):
        self.ingestion = ingestion
        self.embedding_client = embedding_client
        self.store = store
        self.batch_size = batch_size

    @classmethod
    def from_env_file(cls, storage, *, root=None, config_path='.env'):
        embedding = EmbeddingClient.from_env_file(config_path)
        config = QdrantConfig.from_env_file(config_path)
        backend = (dotenv_values(config_path).get('RAG_INDEX_BACKEND') or 'local').lower()
        if backend == 'local':
            store = LocalVectorStore(Path(storage) / 'vectors.sqlite3',
                                     config.collection_for(embedding.config), embedding.config.dimensions)
        elif backend == 'qdrant':
            store = QdrantStore(config, embedding.config)
        else:
            raise IndexingError('RAG_INDEX_BACKEND deve essere local oppure qdrant.')
        return cls(UploadIngestion(Path(storage), root=root), embedding, store, batch_size=config.batch_size)

    def is_indexed_for_current_configuration(self, record):
        """Da verificare prima di esporre un documento come indicizzato."""
        return (record.get('status') in {'completed', 'needs_review'}
                and record.get('index_status') == 'indexed'
                and record.get('index_collection') == self.store.collection
                and record.get('indexed_chunk_count', 0) > 0)

    def list_documents(self):
        with self.ingestion._lock():
            records = self.ingestion._read()['documents']
            return [{key: record.get(key) for key in ('document_id', 'original_filename', 'page_count',
                    'status', 'index_status', 'indexed_chunk_count', 'index_collection')}
                    for record in records]

    def remove_from_index(self, document_id):
        """Remove vectors from the configured index, retaining the uploaded document."""
        with self.ingestion._lock():
            manifest = self.ingestion._read()
            record = next((r for r in manifest['documents'] if r['document_id'] == document_id), None)
            if record is None:
                raise ValueError('Documento sconosciuto.')
            previous_collection = record.get('index_collection')
            if previous_collection and previous_collection != self.store.collection and record.get('index_status') != 'not_indexed':
                raise IndexingError('Il documento appartiene a un altro indice: ripristinare la configurazione originale.')
            record.update(index_status='deleting', updated_at=_now())
            _write_json(self.ingestion.manifest_path, manifest)
            try:
                self.store.delete_document(document_id)
            except Exception:
                record.update(index_status='delete_failed', updated_at=_now())
                _write_json(self.ingestion.manifest_path, manifest)
                raise IndexingError('Rimozione dall’indice fallita; riprovare.') from None
            record.update(index_status='not_indexed', indexed_chunk_count=0, index_error=None, updated_at=_now())
            _write_json(self.ingestion.manifest_path, manifest)
            return dict(record)

    def ingest_and_index(self, pdf_path, original_filename=None):
        record = self.ingestion.ingest_document(pdf_path, original_filename)
        if record['status'] not in {'completed', 'needs_review'}:
            return record
        if record.get('duplicate') and self.is_indexed_for_current_configuration(record):
            return record
        try:
            result = self.index_document(record['document_id'])
        except IndexingError:
            # An unreadable area must remain reviewable even if the index is unavailable.
            with self.ingestion._lock():
                result = next(r for r in self.ingestion._read()['documents']
                              if r['document_id'] == record['document_id'])
                if not regions_for(self.ingestion, result):
                    raise
        result['duplicate'] = record.get('duplicate', False)
        return result

    def index_document(self, document_id):
        with self.ingestion._lock():
            manifest = self.ingestion._read()
            record = next((d for d in manifest['documents'] if d['document_id'] == document_id), None)
            if record is None:
                raise IndexingError('Documento sconosciuto.')
            if record['status'] not in {'completed', 'needs_review'}:
                raise IndexingError('Ingestion non completata: indicizzazione non disponibile.')
            relative = record.get('artifacts', {}).get('chunks')
            if not isinstance(relative, str):
                raise IndexingError('Chunk del documento non disponibili.')
            path = (self.ingestion.storage / relative).resolve()
            if not path.is_relative_to(self.ingestion.storage):
                raise IndexingError('Percorso chunk non valido.')
            record.update(index_status='indexing', index_error=None, index_collection=self.store.collection,
                          updated_at=_now())
            _write_json(self.ingestion.manifest_path, manifest)
            try:
                chunks = json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(chunks, list):
                    raise IndexingError('Chunk non validi.')
                chunks.extend(manual_chunks(self.ingestion, record))
                ids = set()
                for chunk in chunks:
                    if (not isinstance(chunk, dict) or chunk.get('document_id') != document_id
                            or not isinstance(chunk.get('chunk_id'), str) or not chunk['chunk_id']
                            or chunk['chunk_id'] in ids or not isinstance(chunk.get('pages'), list)
                            or not chunk['pages'] or any(type(p) is not int or p < 1 or p > record['page_count'] for p in chunk['pages'])):
                        raise IndexingError('Chunk o provenienza non validi.')
                    ids.add(chunk['chunk_id'])
                # Calcolare tutto prima di modificare i punti esistenti.
                embedded = embed_chunks(chunks, self.embedding_client, batch_size=self.batch_size)
                points = []
                for chunk, vector in embedded:
                    payload = dict(chunk)
                    payload['usage_status'] = chunk_usage(chunk)
                    point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document_id}:{chunk['chunk_id']}"))
                    points.append({'id': point_id, 'vector': vector, 'payload': payload})
                self.store.ensure_collection()
                self.store.replace_document(document_id, points)
                record.update(index_status='indexed' if points else 'not_indexed', indexed_chunk_count=len(points), index_error=None,
                              indexed_at=_now(), updated_at=_now())
            except Exception as exc:
                # Non esporre testo né messaggi arbitrari di servizi in manifest.
                record.update(index_status='failed', index_error=type(exc).__name__, indexed_chunk_count=0,
                              updated_at=_now())
                _write_json(self.ingestion.manifest_path, manifest)
                raise IndexingError(f'Indicizzazione fallita ({type(exc).__name__}); documento non pronto.') from None
            _write_json(self.ingestion.manifest_path, manifest)
            return dict(record)


def main():
    parser = argparse.ArgumentParser(description='Indicizza in Qdrant i chunk di un PDF già elaborato.')
    parser.add_argument('--storage', type=Path, default=Path('work/uploads'))
    parser.add_argument('--config', type=Path, default=Path('.env'))
    parser.add_argument('document_id')
    args = parser.parse_args()
    try:
        indexer = DocumentIndexer.from_env_file(args.storage, root=Path.cwd(), config_path=args.config)
        result = indexer.index_document(args.document_id)
    except (EmbeddingError, IndexingError) as exc:
        parser.exit(1, f'Errore: {exc}\n')
    print(json.dumps({'document_id': result['document_id'], 'index_status': result['index_status'],
                      'indexed_chunk_count': result['indexed_chunk_count'],
                      'collection': result['index_collection']}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
