import io
import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from final_workshop.ingestion.indexing.qdrant import IndexingError, QdrantConfig, QdrantStore


class FakeHTTP:
    def __init__(self, results): self.results, self.requests = list(results), []
    def open(self, request, timeout):
        self.requests.append((request, timeout))
        result = self.results.pop(0)
        if isinstance(result, Exception): raise result
        return io.BytesIO(json.dumps(result).encode())


def response(result): return {'status': 'ok', 'result': result}


def test_qdrant_create_upsert_count():
    client = QdrantStore(QdrantConfig('http://127.0.0.1:6333', 'docs', 5, 'secret'),
                         SimpleNamespace(base_url='http://embedding/v1', model='m', dimensions=3))
    missing = HTTPError('http://localhost', 404, 'missing', {}, None)
    collection = {'config': {'params': {'vectors': {'size': 3, 'distance': 'Cosine'}}}}
    client._opener = FakeHTTP([missing, response(True), response(collection),
                                response({'status':'completed'}), response({'status':'completed'}), response({'count':1})])
    client.ensure_collection(); client.replace_document('doc-1', [{'id':'00000000-0000-0000-0000-000000000001', 'vector':[1,2,3], 'payload':{'document_id':'doc-1'}}])
    calls = client._opener.requests
    assert [r.get_method() for r, _ in calls] == ['GET','PUT','GET','POST','PUT','POST']
    assert calls[3][0].full_url.endswith('/points/delete?wait=true')
    assert calls[4][0].full_url.endswith('/points?wait=true')
    assert calls[0][0].get_header('Api-key') == 'secret'
    assert 'secret' not in repr(client.config)


def test_noncompleted_or_wrong_count_is_failure():
    client = QdrantStore(QdrantConfig('http://127.0.0.1:6333', 'docs', 5),
                         SimpleNamespace(base_url='http://embedding/v1', model='m', dimensions=3))
    client._opener = FakeHTTP([response({'status':'completed'}), response({'status':'completed'}), response({'count':0})])
    with pytest.raises(IndexingError, match='Numero di punti'):
        client.replace_document('doc-1', [{'id':'x'}])
    client._opener = FakeHTTP([response({'status':'acknowledged'})])
    with pytest.raises(IndexingError, match='non completata'):
        client.replace_document('doc-1', [{'id':'x'}])


def test_configuration_from_env_example():
    cfg = QdrantConfig.from_env_file('.env.example')
    assert cfg.url == 'http://127.0.0.1:6333'
    assert cfg.batch_size == 32
    assert cfg.api_key == ''


def test_delete_document_verifies_zero_remaining():
    client = QdrantStore(QdrantConfig('http://127.0.0.1:6333', 'docs', 5),
                         SimpleNamespace(base_url='http://embedding/v1', model='m', dimensions=3))
    client._opener = FakeHTTP([response({}), response({'status': 'completed'}), response({'count': 0})])
    client.delete_document('doc-1')
    calls = client._opener.requests
    assert [r.get_method() for r, _ in calls] == ['GET', 'POST', 'POST']
    assert json.loads(calls[1][0].data)['filter']['must'][0]['match']['value'] == 'doc-1'
    client._opener = FakeHTTP([response({}), response({'status': 'completed'}), response({'count': 1})])
    with pytest.raises(IndexingError, match='non verificata'):
        client.delete_document('doc-1')
