"""Accesso HTTP minimo a Qdrant per l'indicizzazione dei chunk."""

import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class IndexingError(Exception):
    """Errore di indicizzazione senza testo o credenziali."""


@dataclass(frozen=True)
class QdrantConfig:
    url: str
    collection_prefix: str
    timeout_seconds: float
    api_key: str = field(default='', repr=False)
    batch_size: int = 32

    @classmethod
    def from_env_file(cls, path='.env'):
        names = {'QDRANT_URL', 'QDRANT_COLLECTION', 'QDRANT_TIMEOUT_SECONDS', 'QDRANT_API_KEY',
                 'INDEXING_BATCH_SIZE'}
        values = {}
        try:
            lines = Path(path).read_text(encoding='utf-8').splitlines()
            for line in lines:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if line.startswith('export '):
                    line = line[7:].lstrip()
                if '=' not in line:
                    raise ValueError()
                key, raw = line.split('=', 1)
                key = key.strip()
                if key not in names:
                    continue
                if key in values:
                    raise ValueError()
                parts = shlex.split(raw, comments=True, posix=True)
                if len(parts) > 1 or (not parts and key != 'QDRANT_API_KEY'):
                    raise ValueError()
                values[key] = parts[0] if parts else ''
            url = values['QDRANT_URL'].rstrip('/')
            parsed = urlsplit(url)
            if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username
                    or parsed.password or parsed.query or parsed.fragment or parsed.port == 0):
                raise ValueError()
            prefix = values['QDRANT_COLLECTION']
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', prefix):
                raise ValueError()
            timeout = float(values['QDRANT_TIMEOUT_SECONDS'])
            if not 0 < timeout < float('inf'):
                raise ValueError()
            batch_size = int(values['INDEXING_BATCH_SIZE'])
            if batch_size < 1:
                raise ValueError()
        except (OSError, UnicodeError, KeyError, ValueError):
            raise IndexingError('Configurazione Qdrant non valida nel file .env.') from None
        return cls(url, prefix, timeout, values.get('QDRANT_API_KEY', ''), batch_size)

    def collection_for(self, embedding_config):
        identity = json.dumps({'base_url': embedding_config.base_url, 'model': embedding_config.model,
                               'dimensions': embedding_config.dimensions}, sort_keys=True)
        fingerprint = hashlib.sha256(identity.encode()).hexdigest()[:16]
        return f'{self.collection_prefix}_{fingerprint}'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class QdrantStore:
    def __init__(self, config, embedding_config):
        self.config = config
        self.collection = config.collection_for(embedding_config)
        self.dimensions = embedding_config.dimensions
        self._opener = build_opener(_NoRedirect())

    def _request(self, method, path, body=None, *, allow_missing=False):
        payload = None if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.config.api_key:
            headers['api-key'] = self.config.api_key
        req = Request(self.config.url + path, data=payload, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.config.timeout_seconds) as response:
                data = json.load(response)
        except HTTPError as exc:
            if exc.code == 404 and allow_missing:
                return None
            raise IndexingError(f'Qdrant ha risposto con HTTP {exc.code}.') from None
        except (URLError, OSError):
            raise IndexingError('Servizio Qdrant non raggiungibile.') from None
        except (TypeError, ValueError):
            raise IndexingError('Risposta Qdrant non valida.') from None
        if not isinstance(data, dict) or data.get('status') != 'ok' or 'result' not in data:
            raise IndexingError('Risposta Qdrant non valida.')
        return data['result']

    @property
    def _base(self):
        return '/collections/' + self.collection

    def ensure_collection(self):
        current = self._request('GET', self._base, allow_missing=True)
        if current is None:
            self._request('PUT', self._base, {'vectors': {'size': self.dimensions, 'distance': 'Cosine'}})
            current = self._request('GET', self._base)
        try:
            vectors = current['config']['params']['vectors']
            if vectors['size'] != self.dimensions or vectors['distance'].lower() != 'cosine':
                raise ValueError()
        except (KeyError, TypeError, ValueError, AttributeError):
            raise IndexingError('Collection Qdrant incompatibile con modello o dimensioni.') from None

    def search(self, vector, document_ids, limit):
        if not document_ids:
            return []
        result = self._request('POST', self._base + '/points/query', {
            'query': vector, 'limit': limit, 'with_payload': True,
            'filter': {'must': [{'key': 'document_id', 'match': {'any': document_ids}}]},
        })
        if not isinstance(result, dict) or not isinstance(result.get('points'), list):
            raise IndexingError('Risposta di ricerca Qdrant non valida.')
        return result['points']

    def replace_document(self, document_id, points):
        # Il manifest marca il documento non ricercabile prima della sostituzione.
        selector = {'must': [{'key': 'document_id', 'match': {'value': document_id}}]}
        deleted = self._request('POST', self._base + '/points/delete?wait=true', {'filter': selector})
        if not isinstance(deleted, dict) or deleted.get('status') != 'completed':
            raise IndexingError('Eliminazione punti Qdrant non completata.')
        inserted = self._request('PUT', self._base + '/points?wait=true', {'points': points})
        if not isinstance(inserted, dict) or inserted.get('status') != 'completed':
            raise IndexingError('Inserimento punti Qdrant non completato.')
        count = self._request('POST', self._base + '/points/count', {'filter': selector, 'exact': True})
        if not isinstance(count, dict) or count.get('count') != len(points):
            raise IndexingError('Numero di punti Qdrant diverso dai chunk attesi.')

    def delete_document(self, document_id):
        if self._request('GET', self._base, allow_missing=True) is None:
            return
        selector = {'must': [{'key': 'document_id', 'match': {'value': document_id}}]}
        deleted = self._request('POST', self._base + '/points/delete?wait=true', {'filter': selector})
        if not isinstance(deleted, dict) or deleted.get('status') != 'completed':
            raise IndexingError('Eliminazione punti Qdrant non completata.')
        count = self._request('POST', self._base + '/points/count', {'filter': selector, 'exact': True})
        if not isinstance(count, dict) or count.get('count') != 0:
            raise IndexingError('Eliminazione punti Qdrant non verificata.')
