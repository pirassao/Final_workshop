from dataclasses import dataclass
import math
from dotenv import dotenv_values
from typing import Protocol
from ..ingestion.uploads import chunk_usage


@dataclass
class RetrievedChunk:
    document_id: str
    page: int
    text: str
    score: float | None = None
    pages: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()
    usage_status: str = 'usable_with_checks'
    reason_codes: tuple[str, ...] = ()
    table_ids: tuple[str, ...] = ()
    region_id: str | None = None
    chunk_id: str | None = None
    document_name: str | None = None


class PolicyRetrievalError(Exception):
    """Raised when policy retrieval is unavailable or fails."""


class PolicyRetriever(Protocol):
    def search(
        self,
        query: str,
        top_k: int = 5,
    ) -> list[RetrievedChunk]:
        """Return the most relevant passages from indexed policy documents."""
        ...


class PlaceholderPolicyRetriever:
    """Temporary implementation until the real retriever is integrated."""

    def search(
        self,
        query: str,
        top_k: int = 5,
    ) -> list[RetrievedChunk]:
        raise PolicyRetrievalError(
            "Policy document retrieval has not been connected yet."
        )


def similarity_threshold(config_path):
    value = (dotenv_values(config_path).get('RAG_SIMILARITY_THRESHOLD') or '0.50')
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        raise ValueError('RAG_SIMILARITY_THRESHOLD deve essere un numero tra -1 e 1.') from None
    if not math.isfinite(threshold) or not -1 <= threshold <= 1:
        raise ValueError('RAG_SIMILARITY_THRESHOLD deve essere un numero tra -1 e 1.')
    return threshold


class QdrantPolicyRetriever:
    def __init__(self, search_service, min_score=0.50):
        if isinstance(min_score, bool) or not isinstance(min_score, (int, float)) or not math.isfinite(min_score) or not -1 <= min_score <= 1:
            raise ValueError('La soglia di similarità deve essere un numero tra -1 e 1.')
        self.search_service = search_service
        self.min_score = min_score

    def search(self, query: str, top_k: int = 5) -> list[RetrievedChunk]:
        try:
            points = self.search_service.search(query, limit=top_k)
            chunks = []
            for point in points:
                score = point.get('score')
                if (isinstance(score, bool) or not isinstance(score, (int, float))
                        or not math.isfinite(score) or score < self.min_score):
                    continue
                payload = point.get('payload', {})
                usage = chunk_usage(payload)
                if usage not in {'usable_with_checks', 'review_required'}:
                    continue
                pages = payload.get('pages')
                if (not isinstance(pages, list) or not pages
                        or any(type(p) is not int or p < 1 for p in pages)
                        or not isinstance(payload.get('text'), str)
                        or not payload['text'].strip()):
                    continue
                chunks.append(RetrievedChunk(payload['document_id'], pages[0], payload['text'],
                                             point.get('score'), tuple(pages),
                                             tuple(payload.get('warnings', [])), usage,
                                             tuple(payload.get('reason_codes', [])),
                                             tuple(payload.get('table_ids', [])) or
                                             ((payload['table_id'],) if payload.get('table_id') else ()),
                                             payload.get('region_id'), payload.get('chunk_id'),
                                             payload.get('document_name')))
            return chunks
        except Exception as exc:
            raise PolicyRetrievalError('Policy retrieval unavailable.') from exc
