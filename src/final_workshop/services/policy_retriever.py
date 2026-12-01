from dataclasses import dataclass
from typing import Protocol


@dataclass
class RetrievedChunk:
    document_id: str
    page: int
    text: str
    score: float | None = None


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
