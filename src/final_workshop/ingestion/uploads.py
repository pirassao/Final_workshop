"""Ingestion di PDF caricati, indipendente dal corpus annotato e da FastAPI."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

from final_workshop.ingestion.extraction.uploads import extract_uploaded_pdf


def _now():
    return datetime.now(timezone.utc).isoformat()


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def chunk_usage(chunk):
    """Interpret old or unknown chunk contracts conservatively for consumers."""
    if (chunk.get('usage_contract_version') != '1.0'
            or not isinstance(chunk.get('reason_codes'), list)
            or not isinstance(chunk.get('warnings'), list)
            or not chunk.get('document_id') or not chunk.get('pages')):
        return 'unknown'
    status = chunk.get('usage_status')
    if status not in {'usable_with_checks', 'review_required'}:
        return 'unknown'
    if chunk.get('needs_review') is not (status == 'review_required'):
        return 'unknown'
    if status == 'usable_with_checks' and (chunk['reason_codes'] or chunk.get('conflicts')):
        return 'unknown'
    if status == 'review_required' and not chunk['reason_codes']:
        return 'unknown'
    return status


class UploadIngestion:
    """Store locale condivisibile tra processi; una ingestion alla volta per store."""

    def __init__(self, storage_dir: Path, *, root: Path | None = None, max_unreadable_regions: int | None = None):
        self.storage = Path(storage_dir).resolve()
        self.root = Path(root or Path.cwd()).resolve()
        self.manifest_path = self.storage / 'manifest.json'
        self.max_unreadable_regions = (int(os.getenv('MAX_UNREADABLE_REGIONS', '3'))
                                       if max_unreadable_regions is None else max_unreadable_regions)
        if self.max_unreadable_regions < 0:
            raise ValueError('MAX_UNREADABLE_REGIONS must be non-negative')

    @contextmanager
    def _lock(self):
        self.storage.mkdir(parents=True, exist_ok=True)
        with (self.storage / '.lock').open('a+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _read(self):
        if not self.manifest_path.exists():
            return {'schema_version': '1.0', 'documents': []}
        data = json.loads(self.manifest_path.read_text(encoding='utf-8'))
        if data.get('schema_version') != '1.0' or not isinstance(data.get('documents'), list):
            raise ValueError('Manifest upload non valido')
        return data

    def ingest_document(self, pdf_path: Path, original_filename: str | None = None):
        """Registra e processa il file; duplicati esatti restituiscono il record esistente."""
        source = Path(pdf_path)
        # Copia iniziale privata: hash, validazione e conservazione usano gli stessi byte.
        with self._lock():
            fd, temp_name = tempfile.mkstemp(dir=self.storage, prefix='.upload-')
            temp = Path(temp_name)
            try:
                digest = hashlib.sha256()
                size = 0
                with source.open('rb') as inp, os.fdopen(fd, 'wb') as out:
                    while block := inp.read(1024 * 1024):
                        digest.update(block)
                        size += len(block)
                        out.write(block)
                sha = digest.hexdigest()
                manifest = self._read()
                for record in manifest['documents']:
                    if record['sha256'] == sha:
                        return {**record, 'duplicate': True}
                try:
                    with pymupdf.open(temp, filetype='pdf') as pdf:
                        if not pdf.is_pdf or pdf.needs_pass or pdf.page_count < 1:
                            raise ValueError('PDF vuoto, protetto o non valido')
                        pages = pdf.page_count
                except (pymupdf.FileDataError, pymupdf.EmptyFileError, RuntimeError) as exc:
                    raise ValueError('PDF non leggibile o non valido') from exc
                doc_id = 'doc-' + uuid.uuid4().hex
                original = self.storage / 'originals' / (doc_id + '.pdf')
                original.parent.mkdir(parents=True, exist_ok=True)
                os.replace(temp, original)
                record = {'document_id': doc_id, 'original_filename': Path(original_filename or source.name).name,
                          'original_path': str(original.relative_to(self.storage)), 'sha256': sha,
                          'size_bytes': size, 'page_count': pages, 'created_at': _now(),
                          'updated_at': _now(), 'status': 'processing', 'index_status': 'not_indexed', 'warnings': [], 'artifacts': {}}
                manifest['documents'].append(record)
                _write_json(self.manifest_path, manifest)
                result = self._run(manifest, record)
                if result['status'] == 'rejected':
                    # The new document was never accepted or indexed; discard its staging data.
                    manifest['documents'].remove(record)
                    _write_json(self.manifest_path, manifest)
                    original.unlink(missing_ok=True)
                    shutil.rmtree(self.storage / 'results' / doc_id, ignore_errors=True)
                    result['artifacts'] = {}
                return result
            finally:
                temp.unlink(missing_ok=True)

    def reprocess_document(self, document_id: str):
        with self._lock():
            manifest = self._read()
            record = next((d for d in manifest['documents'] if d['document_id'] == document_id), None)
            if record is None:
                raise ValueError('Documento sconosciuto')
            record.update(status='processing', index_status='stale', updated_at=_now(), warnings=[], artifacts={})
            _write_json(self.manifest_path, manifest)
            return self._run(manifest, record)

    def _run(self, manifest, record):
        try:
            original = self.storage / record['original_path']
            if hashlib.sha256(original.read_bytes()).hexdigest() != record['sha256']:
                raise ValueError('Il PDF originale è stato modificato')
            pages, chunks, warnings = extract_uploaded_pdf(original, record['document_id'], root=self.root)
            unreadable_count = sum(len(page.get('unreadable_regions', [])) for page in pages)
            directory = self.storage / 'results' / record['document_id']
            _write_json(directory / 'pages.json', pages)
            _write_json(directory / 'chunks.json', chunks)
            _write_json(directory / 'report.json', {'document_id': record['document_id'], 'warnings': warnings,
                                                     'page_count': len(pages), 'chunk_count': len(chunks),
                                                     'pages': [{'page': p['page'], 'reason_codes': p['reason_codes'],
                                                                'warnings': p['warnings'],
                                                                'table_candidates': [
                                                                    {'table_id': t['table_id'], 'status': t['status'],
                                                                     'classification': t.get('classification'),
                                                                     'classification_reason': t.get('classification_reason'),
                                                                     'classification_signals': t.get('classification_signals')}
                                                                    for t in p['tables']]} for p in pages]})
            status = ('rejected' if unreadable_count > self.max_unreadable_regions else
                      'needs_review' if warnings else 'completed')
            if status == 'rejected':
                warnings.append(f'Troppe aree non leggibili: {unreadable_count} (limite {self.max_unreadable_regions}).')
            record.update(status=status, warnings=warnings, unreadable_region_count=unreadable_count,
                          unreadable_region_limit=self.max_unreadable_regions,
                          artifacts={name: str((directory / (name + '.json')).relative_to(self.storage))
                                     for name in ('pages', 'chunks', 'report')})
        except Exception as exc:
            record.update(status='failed', warnings=[f'{type(exc).__name__}: {exc}'], artifacts={})
        record['updated_at'] = _now()
        _write_json(self.manifest_path, manifest)
        return {**record, 'duplicate': False}



def main():
    parser = argparse.ArgumentParser(description='Ingestion PDF caricati')
    parser.add_argument('--storage', type=Path, default=Path('work/uploads'))
    sub = parser.add_subparsers(dest='command', required=True)
    upload = sub.add_parser('upload')
    upload.add_argument('pdf', type=Path)
    retry = sub.add_parser('reprocess')
    retry.add_argument('document_id')
    args = parser.parse_args()
    service = UploadIngestion(args.storage)
    try:
        result = service.ingest_document(args.pdf) if args.command == 'upload' else service.reprocess_document(args.document_id)
    except (OSError, ValueError) as exc:
        parser.exit(2, f'Errore: {exc}\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result['status'] in {'failed', 'needs_review', 'rejected'} else 0


if __name__ == '__main__':
    raise SystemExit(main())
