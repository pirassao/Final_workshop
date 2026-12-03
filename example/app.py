"""Server locale per confrontare PDF originali e chunk dell'ingestion."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from final_workshop.ingestion.uploads import UploadIngestion  # noqa: E402

HERE = Path(__file__).resolve().parent
STORAGE = Path(os.environ.get('INGESTION_EXAMPLE_STORAGE', HERE / 'storage')).resolve()
SERVICE = UploadIngestion(STORAGE, root=ROOT)
MAX_UPLOAD = 50 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, content, content_type='application/json; charset=utf-8'):
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)

    def record(self, doc_id):
        if not re.fullmatch(r'doc-[a-f0-9]{32}', doc_id):
            return None
        return next((r for r in SERVICE._read()['documents'] if r['document_id'] == doc_id), None)

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path == '/':
                return self.respond(200, (HERE / 'index.html').read_bytes(), 'text/html; charset=utf-8')
            if path == '/api/documents':
                return self.respond(200, SERVICE._read()['documents'])
            match = re.fullmatch(r'/api/documents/(doc-[a-f0-9]{32})(?:/(original)|/(pages|chunks|image)/(\d+))?', path)
            if not match:
                return self.respond(404, {'error': 'Risorsa non trovata'})
            record = self.record(match.group(1))
            if not record:
                return self.respond(404, {'error': 'Documento non trovato'})
            if match.group(2):
                return self.respond(200, (STORAGE / record['original_path']).read_bytes(), 'application/pdf')
            section = match.group(3)
            if not section:
                return self.respond(200, record)
            number = int(match.group(4))
            if number < 1 or number > record['page_count']:
                return self.respond(404, {'error': 'Pagina non trovata'})
            if section == 'image':
                with pymupdf.open(STORAGE / record['original_path']) as pdf:
                    png = pdf[number - 1].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).tobytes('png')
                return self.respond(200, png, 'image/png')
            artifact = record.get('artifacts', {}).get(section)
            data = json.loads((STORAGE / artifact).read_text(encoding='utf-8')) if artifact else []
            result = [p for p in data if p.get('page') == number] if section == 'pages' else [c for c in data if number in c.get('pages', [])]
            return self.respond(200, result)
        except (OSError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
            self.respond(500, {'error': str(exc)})

    def do_POST(self):
        # Il server è solo locale: rifiuta invii cross-origin da altre pagine.
        origin = self.headers.get('Origin')
        if origin and origin not in ('http://127.0.0.1:8765', 'http://localhost:8765'):
            return self.respond(403, {'error': 'Origine non consentita'})
        try:
            match = re.fullmatch(r'/api/documents/(doc-[a-f0-9]{32})/reprocess', self.path)
            if match:
                return self.respond(200, SERVICE.reprocess_document(match.group(1)))
            if self.path != '/api/documents':
                return self.respond(404, {'error': 'Risorsa non trovata'})
            length = int(self.headers.get('Content-Length', '0'))
            content_type = self.headers.get('Content-Type', '')
            if length <= 0 or length > MAX_UPLOAD or not content_type.startswith('multipart/form-data;'):
                return self.respond(400, {'error': 'Seleziona un PDF fino a 50 MB.'})
            body = self.rfile.read(length)
            message = BytesParser(policy=default).parsebytes(
                f'Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n'.encode() + body)
            part = next((p for p in message.iter_parts() if p.get_param('name', header='content-disposition') == 'file'), None)
            if part is None or not part.get_filename():
                return self.respond(400, {'error': 'File mancante.'})
            payload = part.get_payload(decode=True)
            if payload is None:
                return self.respond(400, {'error': 'File non leggibile.'})
            with tempfile.NamedTemporaryFile(suffix='.pdf') as temp:
                temp.write(payload)
                temp.flush()
                result = SERVICE.ingest_document(Path(temp.name), part.get_filename())
            return self.respond(200, result)
        except (OSError, ValueError, TypeError) as exc:
            return self.respond(400, {'error': str(exc)})


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 8765), Handler)
    print('Apri http://127.0.0.1:8765 nel browser. Premi Ctrl+C per terminare.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
