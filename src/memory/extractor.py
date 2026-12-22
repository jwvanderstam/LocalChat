"""
Memory Extractor
================

Analyses a conversation and extracts structured long-term memories via an LLM
call.  Each memory is embedded and deduplicated against existing ones before
being stored.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from ..utils.logging_config import get_logger
from ..utils.scope import ALL_WORKSPACES

if TYPE_CHECKING:
    from ..db import Database
    from ..ollama_client import OllamaClient

logger = get_logger(__name__)

_EXTRACT_SYSTEM = """\
You are a memory extractor.  Read the user's messages below and extract reusable
facts, user preferences, decisions made, and named entities worth remembering.

Output ONLY a JSON array (no prose before or after).  Each element must have:
{
  "content": "<concise one-sentence memory>",
  "memory_type": "<fact|preference|decision|entity>",
  "confidence": <0.0–1.0>
}

Rules:
- Omit trivial, generic, or unhelpful items.
- confidence = 1.0 for definitive statements; lower for uncertain ones.
- Max 10 memories per conversation.
- If nothing worth remembering exists output: []
"""

_JSON_ARRAY_RE = re.compile(r'\[.*\]', re.DOTALL)


class MemoryExtractor:
    """Extract memories from a list of conversation messages."""

    async def extract(
        self,
        conversation_id: str,
        messages: list[dict[str, str]],
        model: str,
        ollama_client: OllamaClient,
        db: Database,
        workspace_id: str | None = None,
    ) -> int:
        """
        Extract and persist memories from a conversation (async).

        Args:
            conversation_id: UUID string of the source conversation.
            messages: List of ``{"role": ..., "content": ...}`` dicts.
            model: Active Ollama model name.
            ollama_client: OllamaClient instance.
            db: Database instance.
            workspace_id: Workspace the source conversation belongs to; the
                memory inherits it, so retrieval can scope to it later.

        Returns:
            Number of new memories stored.
        """
        if not messages:
            db.memories.mark_extracted(conversation_id)
            return 0

        # The user's own turns only. An assistant turn is shaped by retrieved
        # documents, so an instruction planted in one could otherwise be extracted into a
        # memory and resurface in every later conversation in the workspace, long after the
        # document is gone — the one path on which an injection persists. A user turn is
        # stored as typed, never with the retrieved context the prompt wrapped it in. A turn
        # with no role is not assumed to be the user's.
        transcript_parts = []
        for m in messages:
            if m.get('role') != 'user':
                continue
            content = (m.get('content') or '').strip()
            if content:
                transcript_parts.append(f"User: {content[:500]}")  # cap per turn

        if not transcript_parts:
            db.memories.mark_extracted(conversation_id)
            return 0

        transcript = "\n".join(transcript_parts[-20:])  # last 20 turns max

        try:
            raw_memories = await self._call_llm(transcript, model, ollama_client)
        except Exception as exc:  # noqa: BLE001 — the conversation is marked extracted either way; a bad turn is not retried forever
            logger.warning(f"[Memory] LLM extraction failed for conv {conversation_id}: {exc}")
            db.memories.mark_extracted(conversation_id)
            return 0

        inserted = 0
        for item in raw_memories:
            if self._try_persist_memory_item(
                item, conversation_id, ollama_client, db, workspace_id
            ):
                inserted += 1

        db.memories.mark_extracted(conversation_id)
        logger.info(f"[Memory] Extracted {inserted} new memories from conv {conversation_id}")
        return inserted

    def _try_persist_memory_item(
        self,
        item: dict[str, Any],
        conversation_id: str,
        ollama_client: OllamaClient,
        db: Database,
        workspace_id: str | None = None,
    ) -> bool:
        """Embed and store one memory item. Returns True if a new memory was inserted."""
        content = str(item.get("content") or "").strip()
        memory_type = str(item.get("memory_type") or "fact")
        confidence = float(item.get("confidence") or 1.0)
        if not content or len(content) < 5:
            return False
        try:
            embedding_model = ollama_client.get_embedding_model()
            if not embedding_model:
                return False
            ok, embedding = ollama_client.generate_embedding(embedding_model, content)
            if not ok or not embedding:
                return False
            # The workspace the memory will be written to. One with none dedupes across
            # every workspace.
            if db.memories.is_duplicate(embedding, scope=workspace_id or ALL_WORKSPACES):
                logger.debug(f"[Memory] Skipping duplicate: {content[:60]}")
                return False
            db.memories.insert(
                content=content,
                embedding=embedding,
                source_conv_id=conversation_id,
                memory_type=memory_type,
                confidence=confidence,
                workspace_id=workspace_id,
            )
            return True
        except Exception as exc:  # noqa: BLE001 — one memory failing to store is reported to the caller as False
            logger.warning(f"[Memory] Failed to store memory: {exc}")
            return False

    @staticmethod
    async def _call_llm(transcript: str, model: str, ollama_client: OllamaClient) -> list[dict[str, Any]]:
        """Call the LLM and parse the JSON array response (async)."""
        prompt_messages = [
            {"role": "system", "content": _EXTRACT_SYSTEM},
            {"role": "user",   "content": f"Conversation:\n{transcript}"},
        ]
        raw = ""
        async for chunk in ollama_client.generate_chat_response(
            model, prompt_messages, stream=False, temperature=0.0
        ):
            raw += chunk
        match = _JSON_ARRAY_RE.search(raw.strip())
        if not match:
            logger.debug(f"[Memory] No JSON array in LLM output: {raw[:120]!r}")
            return []
        return [item for item in json.loads(match.group(0)) if isinstance(item, dict)]
