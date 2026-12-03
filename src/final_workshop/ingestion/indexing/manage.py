"""Elenco dei documenti e rimozione dall'indice vettoriale configurato."""
import argparse
import json
from pathlib import Path

from final_workshop.ingestion.indexing.qdrant import IndexingError
from final_workshop.ingestion.indexing.service import DocumentIndexer
from final_workshop.clients.embeddings import EmbeddingError


def main():
    parser = argparse.ArgumentParser(description='Gestione documenti nell’indice vettoriale.')
    parser.add_argument('--storage', type=Path, default=Path('work/uploads'))
    parser.add_argument('--config', type=Path, default=Path('.env'))
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    remove = sub.add_parser('remove')
    remove.add_argument('document_id')
    args = parser.parse_args()
    try:
        indexer = DocumentIndexer.from_env_file(args.storage, root=Path.cwd(), config_path=args.config)
        result = indexer.list_documents() if args.command == 'list' else indexer.remove_from_index(args.document_id)
    except (EmbeddingError, IndexingError, ValueError, OSError) as exc:
        parser.exit(1, f'Errore: {exc}\n')
    if args.command == 'remove':
        result = {'document_id': result['document_id'], 'index_status': result['index_status'],
                  'message': 'Vettori rimossi; PDF e risultati locali conservati.'}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
