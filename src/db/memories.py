from __future__ import annotations

import uuid
from typing import Any

import numpy as np

from .. import config
from ..utils.encryption import decrypt as _decrypt
from ..utils.encryption import encrypt as _encrypt
from ..utils.logging_config import get_logger
from ..utils.scope import ALL_WORKSPACES, Scope, scope_predicate
from .connection import DatabaseConnection, DatabaseUnavailableError

logger = get_logger(__name__)

_MIN_SIMILARITY_DEFAULT = 0.50
_DEDUP_THRESHOLD = 0.92


class MemoriesRepository:
    """Long-term memories: insert, search by similarity, retire, and track extraction."""

    def __init__(self, db: DatabaseConnection) -> None:
        self._db = db

    @staticmethod
    def _allowed_workspace_ids(
        scope: Scope, additional_workspace_ids: list[str] | None = None
    ) -> list[str]:
        """Workspaces a query may read from. Empty means ALL_WORKSPACES (no filter)."""
        if scope is ALL_WORKSPACES:
            return []
        scope_predicate(scope, "workspace_id")  # refuses None and "", as every scoped query does
        return [str(scope), *(additional_workspace_ids or [])]

    # ── Write operations ───────────────────────────────────────────────────────

    def insert(
        self,
        content: str,
        embedding: list[float],
        source_conv_id: str | None = None,
        memory_type: str = "fact",
        confidence: float = 1.0,
        workspace_id: str | None = None,
    ) -> str:
        """Insert a memory and return its UUID string."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot insert memory: Database not connected")

        memory_id = str(uuid.uuid4())
        emb_str = self._db._embedding_to_pg_array(np.array(embedding))
        with self._db.get_connection(scope=workspace_id or ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO memories (id, content, embedding, embedding_model, source_conv,
                                         memory_type, confidence, workspace_id)
                    VALUES (%s, %s, %s::vector, %s, %s, %s, %s, %s)
                    """,
                    (memory_id, _encrypt(content), emb_str, config.OLLAMA_EMBEDDING_MODEL, source_conv_id,
                     memory_type, confidence, workspace_id),
                )
                conn.commit()
        logger.debug(f"Inserted memory {memory_id} type={memory_type}")
        return memory_id

    def count_stale(self) -> int:
        """Live memories whose vector another embedding model made."""
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM memories"
                " WHERE deleted_at IS NULL AND embedding_model IS DISTINCT FROM %s",
                (config.OLLAMA_EMBEDDING_MODEL,),
            )
            row = cursor.fetchone()
            return int(row[0]) if row else 0

    def stale_texts(self, after: str | None, limit: int) -> list[tuple[str, str]]:
        """The next *limit* memories to embed again, by id, starting past *after*."""
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT id::text, content FROM memories"
                " WHERE deleted_at IS NULL AND embedding_model IS DISTINCT FROM %s"
                " AND (%s::uuid IS NULL OR id > %s::uuid) ORDER BY id LIMIT %s",
                (config.OLLAMA_EMBEDDING_MODEL, after, after, limit),
            )
            return [(row[0], _decrypt(row[1]) or "") for row in cursor.fetchall()]

    def replace_embeddings(self, vectors: list[tuple[str, list[float]]]) -> None:
        """Give each memory its vector from the current embedding model."""
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.executemany(
                    "UPDATE memories SET embedding = %s::vector, embedding_model = %s WHERE id = %s::uuid",
                    [
                        (self._db._embedding_to_pg_array(vector), config.OLLAMA_EMBEDDING_MODEL, memory_id)
                        for memory_id, vector in vectors
                    ],
                )
            conn.commit()

    def record_use(self, memory_ids: list[str]) -> None:
        """Bump use_count and last_used for the given memory IDs."""
        if not memory_ids or not self._db.is_connected:
            return
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE memories
                    SET use_count = use_count + 1, last_used = CURRENT_TIMESTAMP
                    WHERE id = ANY(%s::uuid[])
                    """,
                    (memory_ids,),
                )
                conn.commit()

    def retire(
        self, memory_id: str, deleted_by: str | None = None, *, scope: Scope
    ) -> bool:
        """Soft-delete a single memory by UUID. Returns True if a live row was retired.

        False also covers "exists, but in another workspace" — the caller reports 404
        either way, so the id space stays opaque.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot delete memory: Database not connected")
        where, params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE memories SET deleted_at = NOW(), deleted_by = %s "
                    "WHERE id = %s::uuid AND deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (deleted_by, memory_id, *params),
                )
                conn.commit()
                return bool(cursor.rowcount > 0)

    def retire_all(self, deleted_by: str | None = None, *, scope: Scope) -> int:
        """Soft-delete every live memory in *scope*. Returns count retired.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot delete memories: Database not connected")
        where, params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE memories SET deleted_at = NOW(), deleted_by = %s "
                    "WHERE deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (deleted_by, *params),
                )
                count = cursor.rowcount
                conn.commit()
        logger.info(f"Soft-deleted {count} memories in scope {scope}")
        return int(count)

    def mark_extracted(self, conversation_id: str) -> None:
        """Record that memories have been extracted for this conversation."""
        if not self._db.is_connected:
            return
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE conversations SET memory_extracted_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (conversation_id,),
                )
                conn.commit()

    # ── Read operations ────────────────────────────────────────────────────────

    def search(
        self,
        embedding: list[float],
        top_k: int = 5,
        min_similarity: float = _MIN_SIMILARITY_DEFAULT,
        additional_workspace_ids: list[str] | None = None,
        *,
        scope: Scope,
    ) -> list[dict[str, Any]]:
        """Return top-k memories ordered by cosine similarity, scoped to a workspace."""
        if not self._db.is_connected:
            return []
        emb_str = self._db._embedding_to_pg_array(np.array(embedding))
        # A memory with no workspace cannot be attributed to one, so it stays
        # invisible rather than surfacing everywhere — same call doc retrieval
        # makes. ALL_WORKSPACES callers still see everything.
        #
        # One scoped transaction per workspace, as document retrieval does: under
        # row-level security a transaction sees only the workspace it is scoped to, so a
        # single ANY(...) query would silently drop the additional ones.
        allowed = self._allowed_workspace_ids(scope, additional_workspace_ids)
        rows: list[Any] = []
        for ws in dict.fromkeys(allowed) if allowed else (scope,):
            rows.extend(self._search_in_scope(emb_str, top_k, min_similarity, scope=ws))
        rows.sort(key=lambda r: r[6], reverse=True)
        return [
            {
                "id": r[0], "content": _decrypt(r[1]), "memory_type": r[2],
                "confidence": r[3], "created_at": r[4].isoformat() if r[4] else None,
                "use_count": r[5], "similarity": float(r[6]),
            }
            for r in rows[:top_k]
        ]

    def _search_in_scope(
        self, emb_str: str, top_k: int, min_similarity: float, *, scope: Scope
    ) -> list[Any]:
        """The top-k memories of one scope, as raw rows ending in their similarity."""
        ws_clause, scope_params = scope_predicate(scope, "workspace_id")
        params: list[Any] = [emb_str, config.OLLAMA_EMBEDDING_MODEL, emb_str, min_similarity, *scope_params, emb_str, top_k]
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT id::text, content, memory_type, confidence,
                           created_at, use_count,
                           1 - (embedding <=> %s::vector) AS similarity
                    FROM memories
                    WHERE embedding_model = %s
                      AND embedding IS NOT NULL
                      AND deleted_at IS NULL
                      AND 1 - (embedding <=> %s::vector) >= %s
                    {ws_clause}
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    tuple(params),
                )
                return list(cursor.fetchall())

    def is_duplicate(
        self,
        embedding: list[float],
        threshold: float = _DEDUP_THRESHOLD,
        *,
        scope: Scope,
    ) -> bool:
        """Return True if a very similar memory already exists in this workspace.

        Scoped deliberately: an unscoped guard lets a memory in one workspace
        suppress the creation of the same memory in another, which is the write
        side of the same isolation failure.
        """
        if not self._db.is_connected:
            return False
        emb_str = self._db._embedding_to_pg_array(np.array(embedding))
        ws_clause, scope_params = scope_predicate(scope, "workspace_id")
        params: list[Any] = [config.OLLAMA_EMBEDDING_MODEL, emb_str, threshold, *scope_params]
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT 1 FROM memories
                    WHERE embedding_model = %s
                      AND embedding IS NOT NULL
                      AND deleted_at IS NULL
                      AND 1 - (embedding <=> %s::vector) >= %s
                    {ws_clause}
                    LIMIT 1
                    """,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    tuple(params),
                )
                return cursor.fetchone() is not None

    def list_page(
        self, limit: int = 200, offset: int = 0, *, scope: Scope
    ) -> list[dict[str, Any]]:
        """Return the memories in *scope*, ordered by creation date descending."""
        if not self._db.is_connected:
            return []
        ws_clause, scope_params = scope_predicate(scope, "workspace_id")
        params: list[Any] = [*scope_params, limit, offset]
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT id::text, content, memory_type, confidence,
                           created_at, last_used, use_count, source_conv::text
                    FROM memories
                    WHERE deleted_at IS NULL
                    {ws_clause}
                    ORDER BY created_at DESC
                    LIMIT %s OFFSET %s
                    """,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    tuple(params),
                )
                rows = cursor.fetchall()
        return [
            {
                "id": r[0], "content": _decrypt(r[1]), "memory_type": r[2],
                "confidence": r[3],
                "created_at": r[4].isoformat() if r[4] else None,
                "last_used": r[5].isoformat() if r[5] else None,
                "use_count": r[6], "source_conv": r[7],
            }
            for r in rows
        ]

    def unextracted_conversations(
        self, limit: int = 10, *, scope: Scope
    ) -> list[dict[str, Any]]:
        """Return conversations whose memory_extracted_at is behind updated_at."""
        if not self._db.is_connected:
            return []
        where, params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id::text, title, updated_at, workspace_id::text
                    FROM conversations
                    WHERE deleted_at IS NULL
                      AND (memory_extracted_at IS NULL OR memory_extracted_at < updated_at)
                    """ + where + " ORDER BY updated_at DESC LIMIT %s",  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (*params, limit),
                )
                rows = cursor.fetchall()
        return [
            {
                "id": r[0], "title": r[1],
                "updated_at": r[2].isoformat() if r[2] else None,
                "workspace_id": r[3],
            }
            for r in rows
        ]
