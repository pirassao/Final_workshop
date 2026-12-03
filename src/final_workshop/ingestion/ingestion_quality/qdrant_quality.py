"""Configurazione separata e verifica senza scritture del Qdrant operativo."""
import os
import uuid
from urllib.parse import urlsplit

from dotenv import dotenv_values

from final_workshop.ingestion.indexing.qdrant import IndexingError, QdrantConfig, QdrantStore


def settings(path):
    values = dotenv_values(path)
    for key in ('QDRANT_TEST_URL', 'QDRANT_TEST_API_KEY'):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


def test_store(path, embedding_config):
    values = settings(path)
    url = (values.get('QDRANT_TEST_URL') or '').rstrip('/')
    if not url:
        raise IndexingError('QDRANT_TEST_URL non configurato')
    parsed = urlsplit(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise IndexingError('QDRANT_TEST_URL non valido')
    if parsed.hostname not in {'localhost', '127.0.0.1', '::1'}:
        raise IndexingError('Qdrant di test deve essere locale')
    operational = QdrantConfig.from_env_file(path)
    a, b = urlsplit(url), urlsplit(operational.url)
    aliases = {'localhost', '127.0.0.1', '::1'}
    host_a = 'loopback' if a.hostname in aliases else a.hostname
    host_b = 'loopback' if b.hostname in aliases else b.hostname
    if (a.scheme, host_a, a.port or (443 if a.scheme == 'https' else 80)) == (b.scheme, host_b, b.port or (443 if b.scheme == 'https' else 80)):
        raise IndexingError('Qdrant di test deve usare un endpoint separato da quello operativo')
    config = QdrantConfig(url, 'quality', operational.timeout_seconds, values.get('QDRANT_TEST_API_KEY') or '', operational.batch_size)
    store = QdrantStore(config, embedding_config)
    store.collection = 'quality_test_' + uuid.uuid4().hex
    return store


def operational_check(path, embedding_config):
    values = settings(path)
    if (values.get('RAG_INDEX_BACKEND') or 'local').lower() != 'qdrant':
        return {'status': 'not_configured', 'reason': 'Il backend operativo configurato non è Qdrant.'}
    try:
        config = QdrantConfig.from_env_file(path)
        if urlsplit(config.url).hostname not in {'localhost', '127.0.0.1', '::1'}:
            return {'status': 'not_run', 'reason': 'Qdrant operativo remoto: controllo disattivato in modalità locale.'}
        store = QdrantStore(config, embedding_config)
        current = store._request('GET', store._base, allow_missing=True)
        if current is None:
            return {'status': 'not_run', 'reason': 'Collection operativa non ancora presente.'}
        vectors = current['config']['params']['vectors']
        if vectors['size'] != store.dimensions or vectors['distance'].lower() != 'cosine':
            return {'status': 'failed', 'reason': 'Dimensioni o distanza incompatibili.'}
        count = store._request('POST', store._base + '/points/count', {'exact': True})
        if not isinstance(count, dict) or not isinstance(count.get('count'), int):
            raise IndexingError('Risposta conteggio non valida')
        if count['count']:
            result = store._request('POST', store._base + '/points/query', {
                'query': [1.] + [0.] * (store.dimensions - 1), 'limit': 1, 'with_payload': False})
            if not isinstance(result, dict) or not isinstance(result.get('points'), list):
                raise IndexingError('Risposta ricerca non valida')
        return {'status': 'passed', 'points': count['count'], 'query_checked': bool(count['count'])}
    except Exception as exc:
        return {'status': 'failed', 'reason': type(exc).__name__}
