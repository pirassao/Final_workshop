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
                # Only expose chunks whose quality contract is understood.
                if chunk_usage(payload) != 'usable_with_checks':
                    continue
                pages = payload.get('pages')
                if (not isinstance(pages, list) or not pages
                        or any(type(p) is not int or p < 1 for p in pages)
                        or not isinstance(payload.get('text'), str)
                        or not payload['text'].strip()):
                    continue
                chunks.append(RetrievedChunk(payload['document_id'], pages[0], payload['text'],
                                             point.get('score'), tuple(pages),
                                             tuple(payload.get('warnings', []))))
            return chunks
        except Exception as exc:
            raise PolicyRetrievalError('Policy retrieval unavailable.') from exc
