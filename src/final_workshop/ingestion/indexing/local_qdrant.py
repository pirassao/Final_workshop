"""Start dedicated local Qdrant servers without touching other services."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[4]
BINARY = ROOT / 'work/qdrant-local/bin/qdrant'


def _healthy(url):
    try:
        with urlopen(url + '/', timeout=1) as response:
            data = json.load(response)
        return isinstance(data, dict) and data.get('title') == 'qdrant - vector search engine'
    except (OSError, ValueError, URLError, HTTPError):
        return False


def ensure_local_qdrant(url, role):
    """Reuse a healthy server, or launch our dedicated local instance once.

    Servers outlive callers, including concurrent web workers and quality runs.
    Only the project's two fixed local endpoints can be started automatically.
    """
    expected = {'operational': (6333, 6334), 'test': (6343, 6344)}
    if role not in expected:
        raise ValueError('Ruolo Qdrant non valido.')
    http_port, grpc_port = expected[role]
    parsed = urlsplit(url.rstrip('/'))
    if (parsed.scheme != 'http' or parsed.hostname not in {'localhost', '127.0.0.1'}
            or parsed.port != http_port or parsed.path not in ('', '/')
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise RuntimeError(f'Avvio automatico {role} disponibile solo su 127.0.0.1:{http_port}.')
    if _healthy(url):
        return False
    if not BINARY.is_file() or not os.access(BINARY, os.X_OK):
        raise RuntimeError('Binario Qdrant locale mancante: consultare StdForQuality_RAG/README.md.')
    directory = ROOT / 'work/qdrant-local' / role
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'startup.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if _healthy(url):
            return False
        env = os.environ.copy()
        env.update(QDRANT__SERVICE__HOST='127.0.0.1', QDRANT__SERVICE__HTTP_PORT=str(http_port),
                   QDRANT__SERVICE__GRPC_PORT=str(grpc_port), QDRANT__TELEMETRY_DISABLED='true')
        with (directory / 'qdrant.log').open('ab') as log:
            process = subprocess.Popen([str(BINARY)], cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if _healthy(url):
                return True
            if process.poll() is not None:
                break
            time.sleep(.2)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise RuntimeError(f'Avvio Qdrant {role} fallito; vedere {directory / "qdrant.log"}.')
