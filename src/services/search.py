"""Searching a workspace's documents for a caller that brings its own model.

Chat retrieves in order to answer; this hands over the passages themselves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .. import config
from ..exceptions import EmbeddingGenerationError
from ..utils.sanitization import sanitize_query
from ..utils.scope import Scope
from .errors import ServiceError

if TYPE_CHECKING:
    from ..rag.processor import DocumentProcessor

NO_MATCH = "No passage in this workspace matches the query."
WEAK_MATCH = "Nothing matches the query well. These are the closest passages:\n"


class SearchService:
    """Retrieval over the workspace a guard authorised."""

    def __init__(self, processor: DocumentProcessor) -> None:
        self._processor = processor

    def passages(self, query: str, scope: Scope) -> str:
        """The passages that match *query*, each fenced and naming its source."""
        try:
            results = self._processor.retrieve_context(sanitize_query(query), scope=scope, strict=True)
        except EmbeddingGenerationError as exc:
            raise ServiceError(
                503, "Search is unavailable: the embedding model did not answer"
            ) from exc
        if not results:
            return NO_MATCH
        passages = self._processor.format_context_for_llm(results, config.MAX_CONTEXT_LENGTH)
        weak = all(r.metadata.get("low_relevance") for r in results)
        return WEAK_MATCH + passages if weak else passages
