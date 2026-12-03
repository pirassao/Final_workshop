import pytest
from final_workshop.ingestion.indexing import local_qdrant


def test_uses_existing_healthy_instance(monkeypatch):
    monkeypatch.setattr(local_qdrant, '_healthy', lambda url: True)
    assert local_qdrant.ensure_local_qdrant('http://127.0.0.1:6333', 'operational') is False
    assert local_qdrant.ensure_local_qdrant('http://localhost:6343', 'test') is False


def test_autostart_rejects_other_ports_and_remote_hosts(monkeypatch):
    monkeypatch.setattr(local_qdrant, '_healthy', lambda url: True)
    for url, role in [('http://127.0.0.1:6333', 'test'), ('http://other-host:6333', 'operational'),
                      ('http://127.0.0.1:6343', 'operational')]:
        with pytest.raises(RuntimeError):
            local_qdrant.ensure_local_qdrant(url, role)


def test_missing_binary_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setattr(local_qdrant, '_healthy', lambda url: False)
    monkeypatch.setattr(local_qdrant, 'BINARY', tmp_path / 'qdrant')
    with pytest.raises(RuntimeError, match='Binario Qdrant locale mancante'):
        local_qdrant.ensure_local_qdrant('http://127.0.0.1:6333', 'operational')
