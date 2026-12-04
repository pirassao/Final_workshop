from unittest.mock import Mock

from final_workshop import serve


def _write_qdrant_config(path, url):
    path.write_text(
        "\n".join(
            [
                "RAG_INDEX_BACKEND=qdrant",
                f"QDRANT_URL={url}",
                "QDRANT_COLLECTION=test_documents",
                "QDRANT_TIMEOUT_SECONDS=5",
                "INDEXING_BATCH_SIZE=8",
            ]
        )
    )
    return path


def test_remote_qdrant_url_does_not_start_local_process(tmp_path, monkeypatch):
    start_local = Mock()
    monkeypatch.setattr(serve, "ensure_local_qdrant", start_local)
    config_path = _write_qdrant_config(
        tmp_path / ".env",
        "http://qdrant:6333",
    )

    serve.prepare_qdrant_backend(config_path)

    start_local.assert_not_called()


def test_loopback_qdrant_url_keeps_local_autostart(tmp_path, monkeypatch):
    start_local = Mock()
    monkeypatch.setattr(serve, "ensure_local_qdrant", start_local)
    config_path = _write_qdrant_config(
        tmp_path / ".env",
        "http://127.0.0.1:6333",
    )

    serve.prepare_qdrant_backend(config_path)

    start_local.assert_called_once_with(
        "http://127.0.0.1:6333",
        "operational",
    )
