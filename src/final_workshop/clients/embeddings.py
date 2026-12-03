"""Client HTTP condiviso per embedding OpenRouter e server vLLM compatibili."""

from __future__ import annotations

import argparse
import json
import math
import shlex
import socket
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class EmbeddingError(Exception):
    """Errore generico del client privo di contenuti sensibili."""


class EmbeddingConfigurationError(EmbeddingError):
    pass


class EmbeddingRequestError(EmbeddingError):
    pass


class EmbeddingResponseError(EmbeddingError):
    pass


@dataclass(frozen=True)
class EmbeddingConfig:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    timeout_seconds: float
    dimensions: int

    @classmethod
    def from_env_file(cls, path: str | Path = '.env') -> 'EmbeddingConfig':
        """Legge solo il file indicato; non modifica né consulta l'ambiente di processo."""
        path = Path(path)
        try:
            lines = path.read_text(encoding='utf-8').splitlines()
        except (OSError, UnicodeError) as exc:
            raise EmbeddingConfigurationError('Impossibile leggere il file di configurazione embedding.') from None
        values = {}
        names = {'EMBEDDING_BASE_URL', 'EMBEDDING_MODEL', 'EMBEDDING_API_KEY',
                 'EMBEDDING_TIMEOUT_SECONDS', 'EMBEDDING_DIMENSIONS'}
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('export '):
                line = line[7:].lstrip()
            if '=' not in line:
                raise EmbeddingConfigurationError(f'Riga {number} del file .env non valida.')
            key, raw = line.split('=', 1)
            key = key.strip()
            if key not in names:
                continue
            if key in values:
                raise EmbeddingConfigurationError(f'Parametro duplicato nel file .env: {key}.')
            try:
                parts = shlex.split(raw, comments=True, posix=True)
            except ValueError:
                raise EmbeddingConfigurationError(f'Valore non valido alla riga {number} del file .env.') from None
            if len(parts) > 1:
                raise EmbeddingConfigurationError(f'Valore non valido alla riga {number} del file .env.')
            values[key] = parts[0] if parts else ''
        required = names - {'EMBEDDING_API_KEY'}
        missing = sorted(key for key in required if not values.get(key))
        if missing:
            raise EmbeddingConfigurationError('Parametri embedding mancanti nel file .env: ' + ', '.join(missing))
        url = values['EMBEDDING_BASE_URL'].rstrip('/')
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            raise EmbeddingConfigurationError('EMBEDDING_BASE_URL non valido.') from None
        if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or port == 0):
            raise EmbeddingConfigurationError('EMBEDDING_BASE_URL non valido.')
        if parsed.hostname.lower() == 'openrouter.ai' and (parsed.scheme != 'https' or not values.get('EMBEDDING_API_KEY')):
            raise EmbeddingConfigurationError('OpenRouter richiede HTTPS e EMBEDDING_API_KEY nel file .env.')
        try:
            timeout = float(values['EMBEDDING_TIMEOUT_SECONDS'])
            dimensions = int(values['EMBEDDING_DIMENSIONS'])
        except ValueError:
            raise EmbeddingConfigurationError('Timeout e dimensione embedding devono essere numeri validi.') from None
        if not math.isfinite(timeout) or timeout <= 0 or dimensions <= 0:
            raise EmbeddingConfigurationError('Timeout e dimensione embedding devono essere positivi.')
        return cls(url, values['EMBEDDING_MODEL'], values.get('EMBEDDING_API_KEY', ''), timeout, dimensions)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class EmbeddingClient:
    """Invia batch di testi e restituisce i vettori nello stesso ordine."""

    def __init__(self, config: EmbeddingConfig):
        self.config = config
        self._opener = build_opener(_NoRedirect())

    @classmethod
    def from_env_file(cls, path: str | Path = '.env') -> 'EmbeddingClient':
        return cls(EmbeddingConfig.from_env_file(path))

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not isinstance(texts, list) or not texts or any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError('Fornire una lista non vuota di testi non vuoti.')
        body = json.dumps({'model': self.config.model, 'input': texts}, ensure_ascii=False).encode('utf-8')
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.config.api_key:
            headers['Authorization'] = f'Bearer {self.config.api_key}'
        request = Request(self.config.base_url + '/embeddings', data=body, headers=headers, method='POST')
        try:
            with self._opener.open(request, timeout=self.config.timeout_seconds) as response:
                payload = json.load(response)
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise EmbeddingRequestError('Autenticazione embedding rifiutata; controllare la chiave e i permessi.') from None
            raise EmbeddingRequestError(f'Il servizio embedding ha risposto con HTTP {exc.code}.') from None
        except (TimeoutError, socket.timeout):
            raise EmbeddingRequestError('Timeout durante la richiesta embedding.') from None
        except URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise EmbeddingRequestError('Timeout durante la richiesta embedding.') from None
            raise EmbeddingRequestError('Servizio embedding non raggiungibile.') from None
        except OSError:
            raise EmbeddingRequestError('Connessione al servizio embedding interrotta.') from None
        except (UnicodeError, ValueError, TypeError):
            raise EmbeddingResponseError('Risposta embedding non valida o non JSON.') from None
        return self._validate(payload, len(texts))

    def _validate(self, payload, count):
        if not isinstance(payload, dict) or not isinstance(payload.get('data'), list) or len(payload['data']) != count:
            raise EmbeddingResponseError('Numero di vettori nella risposta embedding non valido.')
        ordered = [None] * count
        for item in payload['data']:
            if not isinstance(item, dict):
                raise EmbeddingResponseError('Elemento della risposta embedding non valido.')
            index, vector = item.get('index'), item.get('embedding')
            if type(index) is not int or not 0 <= index < count or ordered[index] is not None:
                raise EmbeddingResponseError('Indici della risposta embedding mancanti o duplicati.')
            if not isinstance(vector, list) or len(vector) != self.config.dimensions:
                raise EmbeddingResponseError('Dimensione del vettore embedding non valida.')
            try:
                valid = all(type(x) in (int, float) and math.isfinite(x) for x in vector)
            except OverflowError:
                valid = False
            if not valid:
                raise EmbeddingResponseError('Il vettore embedding contiene valori non numerici o non finiti.')
            ordered[index] = [float(x) for x in vector]
        if any(v is None for v in ordered):
            raise EmbeddingResponseError('Indici della risposta embedding incompleti.')
        return ordered


def main():
    parser = argparse.ArgumentParser(description='Prova il client embedding con testo sintetico.')
    parser.add_argument('--config', type=Path, default=Path('.env'), help='Percorso del file .env')
    args = parser.parse_args()
    try:
        client = EmbeddingClient.from_env_file(args.config)
        vectors = client.embed(['A resident reports a damaged gate.'])
    except (EmbeddingError, ValueError) as exc:
        parser.exit(1, f'Errore: {exc}\n')
    print(f'Embedding ricevuto: {len(vectors)} vettore, {len(vectors[0])} dimensioni.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
