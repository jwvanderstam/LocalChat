"""Searching a workspace's documents for a caller that brings its own model.

Chat retrieves in order to answer; this hands over the passages themselves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .. import config
from ..utils.logging_config import get_logger
from ..utils.sanitization import sanitize_query
from ..utils.scope import Scope
from .errors import ServiceError

if TYPE_CHECKING:
    from ..ollama_client import OllamaClient
    from ..rag.processor import DocumentProcessor

logger = get_logger(__name__)

NO_MATCH = "No passage in this workspace matches the query."
WEAK_MATCH = "Nothing matches the query well. These are the closest passages:\n"


class SearchService:
    """Retrieval over the workspace a guard authorised."""

    def __init__(self, processor: DocumentProcessor, ollama: OllamaClient) -> None:
        self._processor = processor
        self._ollama = ollama

    def passages(self, query: str, scope: Scope) -> str:
        """The passages that match *query*, each fenced and naming its source."""
        query = sanitize_query(query)
        results = self._processor.retrieve_context(query, scope=scope)
        if not results:
            self._require_embeddings(query)
            return NO_MATCH
        passages = self._processor.format_context_for_llm(results, config.MAX_CONTEXT_LENGTH)
        weak = all(r.metadata.get("low_relevance") for r in results)
        return WEAK_MATCH + passages if weak else passages

    def _require_embeddings(self, query: str) -> None:
        """Refuse to call a search empty when it never ran.

        Retrieval answers an embedding failure with no results, so without this an
        unreachable Ollama reads as "your documents say nothing about that".
        """
        model = self._ollama.get_embedding_model()
        if not model or not self._ollama.generate_embedding(model, query)[0]:
            logger.error("[Search] The query could not be embedded")
            raise ServiceError(503, "Search is unavailable: the embedding model did not answer")
