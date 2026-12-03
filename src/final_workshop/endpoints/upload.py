import os
import tempfile
import json
import hashlib
from pathlib import Path

import pymupdf
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from final_workshop.ingestion.reviews import regions_for, reviews_for, save_decision
from final_workshop.ingestion.uploads import _now, _write_json
from final_workshop.ingestion.indexing.qdrant import IndexingError

router = APIRouter()


@router.get('/documents')
def list_documents(request: Request):
    try:
        return {'documents': request.app.state.document_indexer._indexer().list_documents()}
    except Exception:
        raise HTTPException(status_code=503, detail='Document list unavailable') from None


@router.delete('/documents/{document_id}/index')
def remove_document_from_index(document_id: str, request: Request):
    try:
        result = request.app.state.document_indexer._indexer().remove_from_index(document_id)
    except ValueError:
        raise HTTPException(status_code=404, detail='Document not found') from None
    except IndexingError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception:
        raise HTTPException(status_code=503, detail='Index unavailable') from None
    return {'document_id': result['document_id'], 'index_status': result['index_status']}


class RegionDecision(BaseModel):
    decision: str
    description: str = Field(default='', max_length=4000)
    transcription: str = Field(default='', max_length=12000)
    notes: str = Field(default='', max_length=4000)


def get_record(ingestion, document_id):
    record = next((r for r in ingestion._read()['documents'] if r['document_id'] == document_id), None)
    if not record:
        raise HTTPException(status_code=404, detail='Document not found')
    original = (ingestion.storage / record['original_path']).resolve()
    if not original.is_relative_to(ingestion.storage) or not original.is_file():
        raise HTTPException(status_code=404, detail='Document not found')
    if hashlib.sha256(original.read_bytes()).hexdigest() != record['sha256']:
        raise HTTPException(status_code=409, detail='Original document changed')
    return record


@router.get('/documents/{document_id}/regions')
def list_regions(document_id: str, request: Request):
    ingestion = request.app.state.document_indexer._indexer().ingestion
    with ingestion._lock():
        record = get_record(ingestion, document_id)
        decisions = reviews_for(ingestion, record)
        return {'regions': [{**r, 'review': decisions.get(r['region_id'])}
                            for r in regions_for(ingestion, record)], 'index_status': record['index_status']}


@router.post('/documents/{document_id}/regions/{region_id}')
def decide_region(document_id: str, region_id: str, body: RegionDecision, request: Request):
    indexer = request.app.state.document_indexer._indexer()
    ingestion = indexer.ingestion
    with ingestion._lock():
        record = get_record(ingestion, document_id)
        try:
            save_decision(ingestion, record, region_id, body.decision, body.description, body.transcription, body.notes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        manifest = ingestion._read()
        saved = next(r for r in manifest['documents'] if r['document_id'] == document_id)
        saved.update(index_status='stale', updated_at=_now())
        _write_json(ingestion.manifest_path, manifest)
    try:
        indexed = indexer.index_document(document_id)
    except Exception:
        raise HTTPException(status_code=503, detail='Decision saved, but indexing failed. Save again to retry.') from None
    return {'saved': True, 'index_status': indexed['index_status']}


@router.get('/documents/{document_id}/pages/{page}/preview')
def preview_page(document_id: str, page: int, request: Request, table_id: str | None = None,
                 region_id: str | None = None, highlight: bool = False):
    ingestion = request.app.state.document_indexer._indexer().ingestion
    with ingestion._lock():
        record = next((r for r in ingestion._read()['documents'] if r['document_id'] == document_id), None)
        if not record or page < 1 or page > record['page_count']:
            raise HTTPException(status_code=404, detail='Page not found')
        original = (ingestion.storage / record['original_path']).resolve()
        if not original.is_relative_to(ingestion.storage) or not original.is_file():
            raise HTTPException(status_code=404, detail='Document not found')
        data = original.read_bytes()
        if hashlib.sha256(data).hexdigest() != record['sha256']:
            raise HTTPException(status_code=409, detail='Original document changed')
        bbox = None
        if region_id:
            region = next((r for r in regions_for(ingestion, record)
                           if r['page'] == page and r['region_id'] == region_id), None)
            if not region:
                raise HTTPException(status_code=404, detail='Region not found')
            bbox = region['bbox']
        elif table_id:
            relative = record.get('artifacts', {}).get('pages')
            if not relative:
                raise HTTPException(status_code=404, detail='Table not found')
            path = (ingestion.storage / relative).resolve()
            if not path.is_relative_to(ingestion.storage):
                raise HTTPException(status_code=404, detail='Table not found')
            pages = json.loads(path.read_text(encoding='utf-8'))
            table = next((t for p in pages if p['page'] == page for t in p['tables']
                          if t['table_id'] == table_id), None)
            if not table:
                raise HTTPException(status_code=404, detail='Table not found')
            bbox = table['bbox']
        with pymupdf.open(stream=data, filetype='pdf') as pdf:
            pdf_page = pdf[page - 1]
            clip = pymupdf.Rect(bbox) & pdf_page.rect if bbox else pdf_page.rect
            if clip.is_empty:
                raise HTTPException(status_code=404, detail='Area not found')
            if highlight and bbox:
                # Highlight only the in-memory copy, with padding for tiny icons.
                marked = (clip + (-5, -5, 5, 5)) & pdf_page.rect
                pdf_page.draw_rect(marked, color=(1, 0, 0), width=3, overlay=True)
                clip = pdf_page.rect
            image = pdf_page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), clip=clip, alpha=False).tobytes('png')
        return Response(image, media_type='image/png', headers={'Cache-Control': 'no-store'})


@router.post('/documents', status_code=201)
async def upload_document(request: Request, file: UploadFile = File(...)):
    if not file.filename or Path(file.filename).suffix.lower() != '.pdf':
        raise HTTPException(status_code=400, detail='Only PDF files are accepted')
    fd, filename = tempfile.mkstemp(suffix='.pdf')
    path = Path(filename)
    try:
        with os.fdopen(fd, 'wb') as output:
            first = await file.read(1024 * 1024)
            if not first.startswith(b'%PDF-'):
                raise HTTPException(status_code=400, detail='The uploaded file is not a valid PDF')
            output.write(first)
            while block := await file.read(1024 * 1024):
                output.write(block)
        try:
            record = await run_in_threadpool(request.app.state.document_indexer.ingest_and_index,
                                             path, file.filename)
        except ValueError:
            raise HTTPException(status_code=400, detail='The uploaded PDF is invalid') from None
        except Exception:
            raise HTTPException(status_code=503, detail='Document indexing is unavailable or failed') from None
        if record.get('status') == 'rejected':
            raise HTTPException(status_code=422, detail=(
                'This document cannot be uploaded: too many areas could not be read '
                f"({record['unreadable_region_count']}; maximum {record['unreadable_region_limit']})."))
        if record.get('index_status') != 'indexed' or record.get('indexed_chunk_count', 0) < 1:
            raise HTTPException(status_code=503, detail='Document indexing is incomplete; the PDF is not searchable')
        return {
            'document_id': record['document_id'],
            'status': 'ready',
            'index_status': record['index_status'],
            'duplicate': record.get('duplicate', False),
            'warnings': record.get('warnings', []),
            'indexed_chunk_count': record['indexed_chunk_count'],
        }
    finally:
        path.unlink(missing_ok=True)
        await file.close()
