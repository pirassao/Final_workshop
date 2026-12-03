from dataclasses import dataclass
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


class QdrantPolicyRetriever:
    def __init__(self, search_service):
        self.search_service = search_service

    def search(self, query: str, top_k: int = 5) -> list[RetrievedChunk]:
        try:
            points = self.search_service.search(query, limit=top_k)
            chunks = []
            for point in points:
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
                                             payload.get('region_id'), payload.get('chunk_id')))
            return chunks
        except Exception as exc:
            raise PolicyRetrievalError('Policy retrieval unavailable.') from exc
