import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

router = APIRouter()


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
        return {key: record.get(key) for key in
                ('document_id', 'status', 'index_status', 'duplicate', 'warnings', 'indexed_chunk_count')}
    finally:
        path.unlink(missing_ok=True)
        await file.close()
