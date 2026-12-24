"""
Memory Retriever
================

Query-time memory lookup: embeds the query, searches the memories table, and
formats the top-K results for injection into the LLM system prompt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .. import config
from ..ollama_client import query_text
from ..utils.logging_config import get_logger
from ..utils.scope import Scope

if TYPE_CHECKING:
    from ..db import Database
    from ..ollama_client import OllamaClient

logger = get_logger(__name__)

_MEMORY_SECTION_HEADER = (
    "Relevant memories from past conversations (use as background context):"
)


class MemoryRetriever:
    """Retrieve memories relevant to a query and format them for prompt injection."""

    def retrieve(
        self,
        query: str,
        ollama_client: OllamaClient,
        db: Database,
        top_k: int = 3,
        min_similarity: float = config.MEMORY_MIN_SIMILARITY,
        additional_workspace_ids: list[str] | None = None,
        *,
        scope: Scope,
    ) -> list[dict[str, Any]]:
        """
        Return top-k memories relevant to *query*, scoped to a workspace.

        Args:
            query: User query string.
            ollama_client: OllamaClient instance.
            db: Database instance.
            top_k: Maximum memories to return.
            min_similarity: Minimum cosine similarity threshold.
            additional_workspace_ids: Further workspaces the caller may read.
            scope: The workspace the request was authorised for, or ALL_WORKSPACES.

        Returns:
            List of memory dicts (may be empty).
        """
        if not db.is_connected:
            return []

        embedding_model = ollama_client.get_embedding_model()
        if not embedding_model:
            return []

        try:
            ok, embedding = ollama_client.generate_embedding(embedding_model, query_text(embedding_model, query))
            if not ok or not embedding:
                return []
        except Exception as exc:  # noqa: BLE001 — embedding the query is the optional half; no embedding means no memories rather than an error
            logger.debug(f"[Memory] Embedding failed for retrieval: {exc}")
            return []

        try:
            memories = db.memories.search(
                embedding,
                top_k=top_k,
                min_similarity=min_similarity,
                additional_workspace_ids=additional_workspace_ids,
                scope=scope,
            )
        except Exception as exc:  # noqa: BLE001 — vector search over an optional subsystem; the prompt is built without memories
            logger.warning(f"[Memory] Search failed: {exc}")
            return []

        if memories:
            try:
                db.memories.record_use([m["id"] for m in memories])
            except Exception:  # noqa: BLE001 — usage bookkeeping; the memories have already been retrieved and returned
                logger.debug("[Memory] Could not record memory usage", exc_info=True)
            logger.info(f"[Memory] Retrieved {len(memories)} memories for prompt injection")

        return memories

    @staticmethod
    def format_for_prompt(memories: list[dict[str, Any]]) -> str:
        """Return a formatted string for insertion into a system prompt."""
        if not memories:
            return ""
        lines = [_MEMORY_SECTION_HEADER]
        for m in memories:
            tag = m.get("memory_type", "fact").upper()
            lines.append(f"[{tag}] {m['content']}")
        return "\n".join(lines)
