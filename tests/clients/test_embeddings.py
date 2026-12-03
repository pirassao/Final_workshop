import io
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from final_workshop.clients.embeddings import (
    EmbeddingClient, EmbeddingConfig, EmbeddingConfigurationError,
    EmbeddingRequestError, EmbeddingResponseError,
)


def config_file(path, url='https://openrouter.ai/api/v1', key='test-secret', dimensions=3):
    path.write_text(f'EMBEDDING_BASE_URL={url}\nEMBEDDING_MODEL=baai/bge-m3\n'
                    f'EMBEDDING_API_KEY={key}\nEMBEDDING_TIMEOUT_SECONDS=5\n'
                    f'EMBEDDING_DIMENSIONS={dimensions}\n')
    return path


class Opener:
    def __init__(self, value=None, error=None):
        self.value = value
        self.error = error
        self.calls = []
    def open(self, request, timeout):
        self.calls.append((request, timeout))
        if self.error:
            raise self.error
        return io.BytesIO(json.dumps(self.value).encode())


def test_single_batch_and_order(tmp_path):
    client = EmbeddingClient.from_env_file(config_file(tmp_path / '.env'))
    client._opener = Opener({'data': [{'index': 1, 'embedding': [4, 5, 6]},
                                     {'index': 0, 'embedding': [1, 2, 3]}]})
    assert client.embed(['first', 'second']) == [[1., 2., 3.], [4., 5., 6.]]
    request, timeout = client._opener.calls[0]
    assert request.full_url == 'https://openrouter.ai/api/v1/embeddings'
    assert request.get_method() == 'POST'
    assert json.loads(request.data) == {'model': 'baai/bge-m3', 'input': ['first', 'second']}
    assert request.get_header('Authorization') == 'Bearer test-secret'
    assert timeout == 5
    client._opener = Opener({'data': [{'index': 0, 'embedding': [0, 0.1, 1]}]})
    assert client.embed(['one']) == [[0., 0.1, 1.]]


def test_local_no_key_and_env_not_used(tmp_path, monkeypatch):
    monkeypatch.setenv('EMBEDDING_MODEL', 'other-model')
    client = EmbeddingClient.from_env_file(config_file(tmp_path / '.env', url='http://127.0.0.1:8000/v1', key=''))
    client._opener = Opener({'data': [{'index': 0, 'embedding': [1, 2, 3]}]})
    client.embed(['text'])
    request = client._opener.calls[0][0]
    assert request.get_header('Authorization') is None
    assert json.loads(request.data)['model'] == 'baai/bge-m3'


def test_missing_key_and_invalid_config(tmp_path):
    with pytest.raises(EmbeddingConfigurationError, match='richiede HTTPS'):
        EmbeddingClient.from_env_file(config_file(tmp_path / '.env', key=''))
    with pytest.raises(EmbeddingConfigurationError, match='BASE_URL'):
        EmbeddingClient.from_env_file(config_file(tmp_path / '.env', url='https://secret:password@example.test'))
    with pytest.raises(EmbeddingConfigurationError):
        EmbeddingConfig.from_env_file(tmp_path / 'missing')


@pytest.mark.parametrize('data', [
    [], [{'index': 0, 'embedding': [1, 2]}],
    [{'index': 0, 'embedding': [1, '2', 3]}],
    [{'index': 0, 'embedding': [1, True, 3]}],
    [{'index': 0, 'embedding': [1, float('nan'), 3]}],
    [{'index': 1, 'embedding': [1, 2, 3]}],
    [{'embedding': [1, 2, 3]}],
])
def test_invalid_responses(tmp_path, data):
    client = EmbeddingClient.from_env_file(config_file(tmp_path / '.env'))
    client._opener = Opener({'data': data})
    with pytest.raises(EmbeddingResponseError):
        client.embed(['input'])


def test_duplicate_indices_rejected(tmp_path):
    client = EmbeddingClient.from_env_file(config_file(tmp_path / '.env'))
    client._opener = Opener({'data': [{'index': 0, 'embedding': [1, 2, 3]}, {'index': 0, 'embedding': [1, 2, 3]}]})
    with pytest.raises(EmbeddingResponseError):
        client.embed(['one', 'two'])


@pytest.mark.parametrize('error, expected', [
    (TimeoutError('test-secret and sensitive text'), 'Timeout'),
    (URLError(TimeoutError('test-secret')), 'Timeout'),
    (URLError('test-secret'), 'non raggiungibile'),
    (HTTPError('https://openrouter.ai', 401, 'test-secret', {}, None), 'Autenticazione'),
    (HTTPError('https://openrouter.ai', 503, 'test-secret', {}, None), 'HTTP 503'),
])
def test_errors_hide_secrets_and_input(tmp_path, error, expected):
    client = EmbeddingClient.from_env_file(config_file(tmp_path / '.env'))
    client._opener = Opener(error=error)
    with pytest.raises(EmbeddingRequestError, match=expected) as exc:
        client.embed(['sensitive text'])
    assert 'test-secret' not in str(exc.value)
    assert 'sensitive text' not in str(exc.value)
    assert 'test-secret' not in repr(client.config)


def test_input_and_example_config(tmp_path):
    client = EmbeddingClient.from_env_file(config_file(tmp_path / '.env'))
    for value in ([], [''], ['   '], 'abc', [1]):
        with pytest.raises(ValueError):
            client.embed(value)
    example = Path('.env.example').read_text()
    assert 'EMBEDDING_API_KEY=\n' in example
    assert 'sk-or-' not in example
