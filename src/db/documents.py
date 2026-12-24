from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import numpy as np
from psycopg.types.json import Jsonb

from .. import config
from ..utils.logging_config import get_logger
from ..utils.sanitization import escape_sql_like
from ..utils.scope import ALL_WORKSPACES, Scope, scope_predicate
from ..utils.text import content_terms
from .connection import DatabaseConnection, DatabaseUnavailableError, require_retired

if TYPE_CHECKING:
    import psycopg

logger = get_logger(__name__)

_ERR_NOT_CONNECTED = "Cannot search chunks: Database is not connected"
_WORKSPACE_COLUMN = "d.workspace_id"

# Migration 0019's marker. A NULL workspace alone is not enough: a purged workspace's
# retired documents have one too.
_GLOBAL_TIER_SQL = (
    " AND d.workspace_id IS NULL AND d.contributed_at IS NOT NULL AND d.archived_at IS NULL"
)


def _tier_predicate(scope: Scope, global_tier: bool) -> tuple[str, list[str]]:
    """The rows a search reads: *scope*'s own, or the global tier.

    The global tier still opens its connection with *scope*, so row-level security
    applies and the tier is read-only to it (0019).
    """
    if global_tier:
        return _GLOBAL_TIER_SQL, []
    return scope_predicate(scope, _WORKSPACE_COLUMN)


class DocumentsRepository:
    """Documents and their chunks: insert, search, retire and purge."""

    def __init__(self, db: DatabaseConnection) -> None:
        self._db = db

    def insert(
        self,
        filename: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        content_hash: str | None = None,
        doc_type: str | None = None,
        chunker_version: str | None = None,
        workspace_id: str | None = None,
        language: str | None = None,
        source_id: str | None = None,
        conn: psycopg.Connection | None = None,
        *,
        scope: Scope,
    ) -> int:
        """Insert a new document row.

        Pass ``conn`` to run as part of a caller-owned transaction (e.g. the
        ingest pipeline's final delete+insert+insert-chunks block) — the
        caller is then responsible for commit/rollback.
        """
        # PostgreSQL text columns reject NUL (0x00) bytes; strip them defensively.
        filename = filename.replace('\x00', '')
        content = content.replace('\x00', '')

        logger.debug(f"Inserting document: {filename}")

        # Deliberately not encrypted: nothing reads this column back, and the same text
        # sits in plain text in document_chunks.chunk_text, which is what retrieval
        # actually reads. chunk_text cannot be encrypted either: chunk_tsv is
        # GENERATED ALWAYS AS to_tsvector(chunk_text), so encrypting it removes
        # the lexical arm of hybrid search. Document text at rest is protected by
        # disk/volume encryption; see SECURITY.md.
        def _insert(cursor: Any) -> int:
            cursor.execute(
                "INSERT INTO documents"
                " (filename, content, metadata, content_hash, doc_type, chunker_version, workspace_id, language, source_id)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (filename, content, Jsonb(metadata or {}), content_hash, doc_type, chunker_version, workspace_id, language, source_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise AssertionError("INSERT ... RETURNING id always returns a row")
            return int(row[0])

        if conn is not None:
            with conn.cursor() as cursor:
                doc_id = _insert(cursor)
            logger.info(f"Document inserted with ID: {doc_id}")
            return doc_id

        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot insert document: Database is not connected")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                doc_id = _insert(cursor)
            conn.commit()
        logger.info(f"Document inserted with ID: {doc_id}")
        return doc_id

    def update(
        self,
        doc_id: int,
        content: str,
        metadata: dict[str, Any] | None = None,
        content_hash: str | None = None,
        doc_type: str | None = None,
        chunker_version: str | None = None,
        language: str | None = None,
        conn: psycopg.Connection | None = None,
        *,
        source_id: str | None,
        scope: Scope,
    ) -> None:
        """Update an existing document's content in place — used when re-ingesting
        a changed file under the same filename. The document id is preserved so
        citations that reference it stay valid; only the chunks underneath are
        replaced (see ``soft_delete_chunks_for_document``).

        ``source_id`` is the connector the new content came from; None makes the document
        an upload, which no connector may replace or retire.

        Pass ``conn`` to run as part of a caller-owned transaction.
        """
        content = content.replace('\x00', '')

        def _update(cursor: Any) -> None:
            cursor.execute(
                "UPDATE documents SET content = %s, metadata = %s, content_hash = %s,"
                " doc_type = %s, chunker_version = %s, language = %s, source_id = %s WHERE id = %s",
                (content, Jsonb(metadata or {}), content_hash, doc_type, chunker_version, language,
                 source_id, doc_id),
            )

        if conn is not None:
            with conn.cursor() as cursor:
                _update(cursor)
            logger.info(f"Document {doc_id} updated in place")
            return

        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot update document: Database is not connected")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                _update(cursor)
            conn.commit()
        logger.info(f"Document {doc_id} updated in place")

    def retire_chunks(
        self,
        doc_id: int,
        conn: psycopg.Connection | None = None,
        *,
        scope: Scope,
    ) -> None:
        """Retire all live chunks of a document ahead of inserting its replacement
        set — used when re-ingesting changed content under the same document id.
        Rows are kept (not DELETEd) so existing citations still resolve.

        Pass ``conn`` to run as part of a caller-owned transaction.
        """
        def _retire(cursor: Any) -> None:
            cursor.execute(
                "UPDATE document_chunks SET deleted_at = NOW()"
                " WHERE document_id = %s AND deleted_at IS NULL",
                (doc_id,),
            )

        if conn is not None:
            with conn.cursor() as cursor:
                _retire(cursor)
            return

        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot retire chunks: Database is not connected")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                _retire(cursor)
            conn.commit()
        logger.info(f"Retired existing chunks for document {doc_id}")

    def retire(
        self, doc_id: int, deleted_by: str | None = None, *, scope: Scope
    ) -> bool:
        """
        Soft-delete a document by setting deleted_at / deleted_by.

        Chunks are excluded from live RAG queries via the JOIN on documents.deleted_at;
        the chunk rows themselves are left intact so citation history remains valid.

        Returns False when no live document with that id exists *in scope* — which a
        caller reports as 404, so a document in another workspace is indistinguishable
        from one that never existed.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot delete document: Database is not connected")

        logger.debug("Soft-deleting document ID: %s", doc_id)
        where, params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE documents SET deleted_at = NOW(), deleted_by = %s"
                    " WHERE id = %s AND deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (deleted_by, doc_id, *params),
                )
                matched = cursor.rowcount
                conn.commit()
        if not matched:
            logger.info("Document %s not deleted: no live document with that id in scope", doc_id)
            return False
        logger.info("Document %s soft-deleted", doc_id)
        return True

    def purge(self, doc_id: int) -> bool:
        """
        Hard-delete a retired document only when no chunk_stats row exists for any of its chunks.
        Returns False when citations block the purge; True on success.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot purge document: Database is not connected")

        logger.debug("Purge requested for document ID: %s", doc_id)
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                require_retired(cursor, "documents", doc_id)
                # Citation precondition: any chunk that was retrieved blocks the purge.
                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM chunk_stats cs
                        JOIN document_chunks dc ON dc.id = cs.chunk_id
                        WHERE dc.document_id = %s
                    )
                    """,
                    (doc_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    raise AssertionError("SELECT EXISTS always returns a row")
                if row[0]:
                    logger.info("Purge of document %s blocked: chunk_stats references exist", doc_id)
                    return False

                cursor.execute("DELETE FROM document_chunks WHERE document_id = %s", (doc_id,))
                cursor.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
                conn.commit()
        logger.info("Document %s permanently purged", doc_id)
        return True

    def insert_chunks(
        self,
        chunks_data: Sequence[tuple[int, str, int, list[float] | np.ndarray] | dict[str, Any]],
        conn: psycopg.Connection | None = None,
        *,
        scope: Scope,
    ) -> list[int]:
        """Accepts ``(doc_id, chunk_text, chunk_index, embedding)`` tuples or equivalent dicts with optional metadata.

        Pass ``conn`` to run as part of a caller-owned transaction.
        """
        if not chunks_data:
            return []

        if conn is None and not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot insert chunks: Database is not connected")

        logger.debug(f"Inserting batch of {len(chunks_data)} chunks")

        # Pre-process all rows outside the DB connection to keep CPU work
        # separate from network I/O.
        insert_sql = (
            "INSERT INTO document_chunks"
            " (document_id, chunk_text, chunk_index, embedding, embedding_model, metadata)"
            " VALUES (%s, %s, %s, %s::vector, %s, %s)"
            " RETURNING id"
        )
        rows = []
        for chunk in chunks_data:
            if isinstance(chunk, dict):
                doc_id = chunk['doc_id']
                chunk_text = chunk['chunk_text']
                chunk_index = chunk['chunk_index']
                embedding = chunk['embedding']
                metadata = chunk.get('metadata', {})
            else:
                doc_id, chunk_text, chunk_index, embedding = chunk
                metadata = {}
            rows.append((
                doc_id,
                chunk_text.replace('\x00', ''),
                chunk_index,
                self._db._embedding_to_pg_array(embedding),
                config.OLLAMA_EMBEDDING_MODEL,
                Jsonb(metadata),
            ))

        # Pipeline mode batches all INSERT statements in one round-trip.
        # RETURNING id is collected after the pipeline flushes.
        def _insert_all(active_conn: psycopg.Connection, cursor: Any) -> list[int]:
            with active_conn.pipeline():
                for row in rows:
                    cursor.execute(insert_sql, row)
            # Fetch RETURNING results after pipeline flush (outside pipeline block).
            return [r[0] for r in cursor.fetchall()]

        chunk_ids: list[int]
        if conn is not None:
            with conn.cursor() as cursor:
                chunk_ids = _insert_all(conn, cursor)
        else:
            with self._db.get_connection(scope=scope) as owned_conn:
                with owned_conn.cursor() as cursor:
                    chunk_ids = _insert_all(owned_conn, cursor)
                owned_conn.commit()
        logger.info(f"Successfully inserted {len(chunks_data)} chunks")
        return chunk_ids

    def count_stale(self) -> int:
        """Live chunks whose vector another embedding model made; search does not see them."""
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM document_chunks"
                " WHERE deleted_at IS NULL AND embedding_model IS DISTINCT FROM %s",
                (config.OLLAMA_EMBEDDING_MODEL,),
            )
            row = cursor.fetchone()
            return int(row[0]) if row else 0

    def stale_texts(self, after: int | None, limit: int) -> list[tuple[int, str]]:
        """The next *limit* chunks to embed again, by id, starting past *after*."""
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, chunk_text FROM document_chunks"
                " WHERE deleted_at IS NULL AND embedding_model IS DISTINCT FROM %s AND id > %s"
                " ORDER BY id LIMIT %s",
                (config.OLLAMA_EMBEDDING_MODEL, after or 0, limit),
            )
            return list(cursor.fetchall())

    def replace_embeddings(self, vectors: list[tuple[int, list[float]]]) -> None:
        """Give each chunk its vector from the current embedding model."""
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.executemany(
                    "UPDATE document_chunks SET embedding = %s::vector, embedding_model = %s WHERE id = %s",
                    [
                        (self._db._embedding_to_pg_array(vector), config.OLLAMA_EMBEDDING_MODEL, chunk_id)
                        for chunk_id, vector in vectors
                    ],
                )
            conn.commit()

    def search_similar(
        self,
        query_embedding: list[float] | np.ndarray,
        top_k: int = 5,
        min_similarity: float = 0.0,
        file_type_filter: str | None = None,
        filename_filter: list[str] | None = None,
        source_ids: list[str] | None = None,
        *,
        scope: Scope,
        global_tier: bool = False,
    ) -> list[tuple[str, str, int, float, dict[str, Any], int]]:
        """Search via pgvector HNSW; min_similarity applied at DB level to avoid transferring chunks that fail the threshold."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError(_ERR_NOT_CONNECTED)

        logger.debug(f"Searching for top {top_k} similar chunks (min_similarity={min_similarity})")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                embedding_str = self._db._embedding_to_pg_array(query_embedding)
                max_distance = 1.0 - min_similarity  # cosine distance = 1 - similarity

                where_extra = ""
                params: list[Any] = [embedding_str, config.OLLAMA_EMBEDDING_MODEL]
                if file_type_filter:
                    where_extra += "  AND d.filename LIKE %s\n"
                    params.append(f'%{file_type_filter}')
                    logger.debug(f"Searching with file type filter: {file_type_filter}")
                if filename_filter:
                    where_extra += "  AND d.filename = ANY(%s)\n"
                    params.append(filename_filter)
                    logger.debug(f"Searching with filename filter: {len(filename_filter)} file(s)")
                scope_sql, scope_params = _tier_predicate(scope, global_tier)
                where_extra += f"{scope_sql}\n"
                params.extend(scope_params)
                if source_ids:
                    where_extra += "  AND d.source_id = ANY(%s)\n"
                    params.append(source_ids)
                params.extend([max_distance, top_k])

                cursor.execute(
                    f"""
                    WITH q AS (SELECT %s::vector AS emb)
                    SELECT dc.chunk_text, d.filename, dc.chunk_index,
                           1 - (dc.embedding <=> q.emb) AS similarity,
                           dc.metadata, dc.id
                    FROM document_chunks dc
                    JOIN documents d ON dc.document_id = d.id
                    CROSS JOIN q
                    WHERE dc.embedding_model = %s
                      AND dc.embedding IS NOT NULL
                      AND dc.deleted_at IS NULL
                      AND d.deleted_at IS NULL
                    {where_extra}  AND (dc.embedding <=> q.emb) <= %s
                    ORDER BY dc.embedding <=> q.emb
                    LIMIT %s
                    """,  # nosec B608  # literal clauses with %s and the scope fragment
                    params,
                )

                results = cursor.fetchall()
                logger.debug(f"Found {len(results)} similar chunks")
                return [(r[0], r[1], r[2], r[3], r[4] or {}, r[5]) for r in results]

    def similarity_for_chunks(
        self, query_embedding: list[float] | np.ndarray, chunk_ids: list[int], *, scope: Scope
    ) -> dict[int, float]:
        """Cosine similarity of the query to each named chunk, for candidates vector search did not return."""
        if not chunk_ids:
            return {}
        if not self._db.is_connected:
            raise DatabaseUnavailableError(_ERR_NOT_CONNECTED)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT dc.id, 1 - (dc.embedding <=> %s::vector)
                    FROM document_chunks dc
                    JOIN documents d ON dc.document_id = d.id
                    WHERE dc.id = ANY(%s)
                      AND dc.embedding_model = %s
                      AND dc.embedding IS NOT NULL
                      AND dc.deleted_at IS NULL
                      AND d.deleted_at IS NULL
                    """,
                    (self._db._embedding_to_pg_array(query_embedding), chunk_ids, config.OLLAMA_EMBEDDING_MODEL),
                )
                return {row[0]: float(row[1]) for row in cursor.fetchall()}

    def search_lexical(
        self,
        query: str,
        top_k: int = 5,
        file_type_filter: str | None = None,
        filename_filter: list[str] | None = None,
        source_ids: list[str] | None = None,
        *,
        scope: Scope,
        global_tier: bool = False,
    ) -> list[tuple[str, str, int, float, dict[str, Any], int]]:
        """Full-corpus lexical search via tsvector/GIN — an independent retrieval
        arm, not a rerank of vector-search candidates. A chunk can surface here
        even if vector search never returned it (e.g. an exact code/identifier
        the embedding model doesn't represent well).

        Returns the same (chunk_text, filename, chunk_index, score, metadata,
        chunk_id) shape as search_similar_chunks so callers can merge both sets.
        score is ts_rank_cd normalized to [0, 1) via rank-normalization option 32,
        comparable in scale to search_similar_chunks' cosine similarity.

        Many chunks tie on that score, so the id decides between them. Without it the
        chunks at the LIMIT changed whenever any other document was added.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError(_ERR_NOT_CONNECTED)
        # Any content word, not every word. plainto_tsquery ANDs every token, and the
        # 'simple' configuration keeps stop words, so a question would match only a chunk
        # holding all of "how do i restore the database from a backup".
        # ts_rank_cd still rewards a chunk for matching more of the terms, and closer.
        terms = content_terms(query or "")
        if not terms:
            return []

        logger.debug(f"Lexical search for top {top_k} chunks")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                where_extra = ""
                params: list[Any] = [" | ".join(terms)]
                if file_type_filter:
                    where_extra += "  AND d.filename LIKE %s\n"
                    params.append(f'%{file_type_filter}')
                if filename_filter:
                    where_extra += "  AND d.filename = ANY(%s)\n"
                    params.append(filename_filter)
                scope_sql, scope_params = _tier_predicate(scope, global_tier)
                where_extra += f"{scope_sql}\n"
                params.extend(scope_params)
                if source_ids:
                    where_extra += "  AND d.source_id = ANY(%s)\n"
                    params.append(source_ids)
                params.append(top_k)

                cursor.execute(
                    f"""
                    WITH q AS (SELECT to_tsquery('simple', %s) AS tsq)
                    SELECT dc.chunk_text, d.filename, dc.chunk_index,
                           ts_rank_cd(dc.chunk_tsv, q.tsq, 32) AS score,
                           dc.metadata, dc.id
                    FROM document_chunks dc
                    JOIN documents d ON dc.document_id = d.id
                    CROSS JOIN q
                    WHERE dc.chunk_tsv @@ q.tsq
                      AND dc.deleted_at IS NULL
                      AND d.deleted_at IS NULL
                    {where_extra}
                    ORDER BY score DESC, dc.id
                    LIMIT %s
                    """,  # nosec B608  # literal clauses with %s and the scope fragment
                    params,
                )

                results = cursor.fetchall()
                logger.debug(f"Found {len(results)} lexical matches")
                return [(r[0], r[1], r[2], r[3], r[4] or {}, r[5]) for r in results]

    def adjacent_chunks(
        self, document_id: int, chunk_index: int, window_size: int = 1, *, scope: Scope
    ) -> list[tuple[str, int]]:
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot get adjacent chunks: Database is not connected")

        logger.debug(
            f"Getting adjacent chunks for doc {document_id}, chunk {chunk_index}, window {window_size}"
        )
        # document_chunks has no workspace of its own; it borrows the document's.
        where, params = scope_predicate(scope, _WORKSPACE_COLUMN)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT dc.chunk_text, dc.chunk_index
                    FROM document_chunks dc
                    JOIN documents d ON d.id = dc.document_id
                    WHERE dc.document_id = %s
                      AND dc.chunk_index BETWEEN %s AND %s
                      AND d.deleted_at IS NULL
                    """ + where + " ORDER BY dc.chunk_index",  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (document_id, chunk_index - window_size, chunk_index + window_size, *params),
                )
                results = cursor.fetchall()
                logger.debug(f"Retrieved {len(results)} adjacent chunks")
                return list(results)

    def citable_chunk_ids(self, chunk_ids: list[int], *, scope: Scope, global_tier: bool) -> set[int]:
        """Those of *chunk_ids* an answer in *scope* can cite: its own, with *global_tier* the tier's too."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot check chunks: Database is not connected")

        own_sql, own_params = _tier_predicate(scope, False)
        global_sql = f" OR (TRUE{_GLOBAL_TIER_SQL})" if global_tier else ""
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT dc.id FROM document_chunks dc"
                    " JOIN documents d ON d.id = dc.document_id"
                    " WHERE dc.id = ANY(%s) AND dc.deleted_at IS NULL AND d.deleted_at IS NULL"
                    # Outside the OR: installation-wide, own_sql is empty and admits every row.
                    " AND d.archived_at IS NULL"
                    f" AND ((TRUE{own_sql}){global_sql})",  # nosec B608  # literal fragments, values are %s
                    (chunk_ids, *own_params),
                )
                return {row[0] for row in cursor.fetchall()}

    def chunk_by_id(self, chunk_id: int, *, scope: Scope) -> dict[str, Any] | None:
        """Return a chunk, or None when no live chunk with that id exists in scope.

        Chunk ids are sequential integers, so an unscoped lookup would let anyone walk
        the whole corpus one id at a time.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot get chunk: Database is not connected")

        where, params = scope_predicate(scope, _WORKSPACE_COLUMN)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT dc.id, dc.document_id, dc.chunk_index, dc.chunk_text, dc.metadata"
                    " FROM document_chunks dc"
                    " JOIN documents d ON d.id = dc.document_id"
                    " WHERE dc.id = %s AND d.deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (chunk_id, *params),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        return {
            'id': row[0],
            'document_id': row[1],
            'chunk_index': row[2],
            'chunk_text': row[3],
            'metadata': row[4] or {},
        }

    def count(self, *, scope: Scope) -> int:
        """Return the number of live documents in *scope*."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot get document count: Database is not connected")

        scope_sql, scope_params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"SELECT COUNT(*) FROM documents WHERE deleted_at IS NULL{scope_sql}",  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    scope_params,
                )
                row = cursor.fetchone()
                if row is None:
                    raise AssertionError("SELECT COUNT(*) always returns a row")
                count = int(row[0])
                logger.debug(f"Document count: {count}")
                return count

    def chunk_count(self, *, scope: Scope) -> int:
        """Return the number of chunks of live documents in *scope*."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot get chunk count: Database is not connected")

        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE_COLUMN)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT COUNT(*) FROM document_chunks dc
                    JOIN documents d ON dc.document_id = d.id
                    WHERE d.deleted_at IS NULL{scope_sql}
                    """,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    scope_params,
                )
                row = cursor.fetchone()
                if row is None:
                    raise AssertionError("SELECT COUNT(*) always returns a row")
                count = int(row[0])
                logger.debug(f"Chunk count: {count}")
                return count

    def list_all(self, *, scope: Scope) -> list[dict[str, Any]]:
        """List live documents in *scope* (id, filename, created_at, chunk_count, injection_flags, shared_globally)."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot get documents: Database is not connected")

        logger.debug("Getting all documents")
        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE_COLUMN)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(f"""
                    SELECT d.id, d.filename, d.created_at, COUNT(dc.id) AS chunk_count,
                           d.metadata -> 'injection_flags',
                           -- A live contribution is keyed on (filename, source
                           -- project), so that is the link back. Migration 0019's read policy is
                           -- what lets a scoped transaction see the global row at all.
                           EXISTS (
                               SELECT 1 FROM documents g
                               WHERE g.source_project_id = d.workspace_id
                                 AND g.filename = d.filename
                                 AND g.workspace_id IS NULL AND g.contributed_at IS NOT NULL
                                 AND g.archived_at IS NULL AND g.deleted_at IS NULL
                           )
                    FROM documents d
                    LEFT JOIN document_chunks dc ON d.id = dc.document_id
                    WHERE d.deleted_at IS NULL{scope_sql}
                    GROUP BY d.id, d.filename, d.created_at
                    ORDER BY d.created_at DESC
                """, scope_params)  # nosec B608  # scope_predicate fragment: literal column, value is %s
                rows = cursor.fetchall()
                documents = [
                    {
                        'id': row[0],
                        'filename': row[1],
                        'created_at': row[2].isoformat() if row[2] else None,
                        'chunk_count': row[3],
                        # Absent on a document ingested before the scan existed.
                        'injection_flags': row[4] or [],
                        'shared_globally': bool(row[5]),
                    }
                    for row in rows
                ]
                logger.debug(f"Retrieved {len(documents)} documents")
                return documents

    def exists(
        self,
        filename: str,
        workspace_id: str | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Return ``(exists, doc_info)``; doc_info has id, created_at, chunk_count, content_hash.

        Scoped to ``workspace_id`` — filename uniqueness is per-workspace, not
        global. ``IS NOT DISTINCT FROM`` matches NULL-workspace_id documents
        against each other without matching a real workspace's documents. A global
        contribution has no workspace either, and is never matched: an upload naming
        no workspace must not update what every workspace reads.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot check document existence: Database is not connected")

        logger.debug(f"Checking if document exists: {filename} (workspace={workspace_id})")
        with self._db.get_connection(scope=workspace_id or ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT d.id, d.created_at, COUNT(dc.id) AS chunk_count, d.content_hash
                    FROM documents d
                    LEFT JOIN document_chunks dc ON d.id = dc.document_id AND dc.deleted_at IS NULL
                    WHERE d.filename = %s AND d.deleted_at IS NULL
                      AND d.workspace_id IS NOT DISTINCT FROM %s
                      AND d.contributed_at IS NULL
                    GROUP BY d.id, d.created_at, d.content_hash
                """, (filename, workspace_id))
                row = cursor.fetchone()
                if row:
                    doc_info = {
                        'id': row[0],
                        'created_at': row[1].isoformat() if row[1] else None,
                        'chunk_count': row[2],
                        'content_hash': row[3],
                    }
                    logger.debug(f"Document exists: {filename} (ID: {row[0]})")
                    return True, doc_info
                logger.debug(f"Document does not exist: {filename}")
                return False, {}

    def chunk_statistics(self, *, scope: Scope) -> dict[str, Any]:
        """Return statistics about the chunks of live documents in *scope*, with samples."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot get chunk statistics: Database is not connected")

        logger.debug("Getting chunk statistics")
        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE_COLUMN)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS total,
                           COUNT(dc.embedding) AS with_embeddings,
                           AVG(LENGTH(dc.chunk_text)) AS avg_length
                    FROM document_chunks dc
                    JOIN documents d ON dc.document_id = d.id
                    WHERE d.deleted_at IS NULL{scope_sql}
                    """,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    scope_params,
                )
                row = cursor.fetchone()
                if row is None:
                    raise AssertionError("SELECT COUNT(*)/AVG(...) always returns a row")
                total = row[0]
                with_embeddings = row[1]
                avg_length = float(row[2]) if row[2] else 0.0

                cursor.execute(
                    f"""
                    SELECT d.filename, dc.chunk_index, dc.chunk_text,
                           LENGTH(dc.chunk_text) AS length,
                           dc.embedding IS NOT NULL AS has_embedding
                    FROM document_chunks dc TABLESAMPLE SYSTEM(1)
                    JOIN documents d ON dc.document_id = d.id
                    WHERE d.deleted_at IS NULL{scope_sql}
                    LIMIT 3
                    """,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    scope_params,
                )
                samples = [
                    {
                        'filename': r[0],
                        'chunk_index': r[1],
                        'preview': r[2][:200] + '...' if len(r[2]) > 200 else r[2],
                        'length': r[3],
                        'has_embedding': r[4],
                    }
                    for r in cursor.fetchall()
                ]

                stats = {
                    'total_chunks': total,
                    'chunks_with_embeddings': with_embeddings,
                    'chunks_without_embeddings': total - with_embeddings,
                    'avg_chunk_length': round(avg_length, 2),
                    'sample_chunks': samples,
                }
                logger.info(f"Chunk statistics: {total} total, {with_embeddings} with embeddings")
                return stats

    def search_text(
        self, search_text: str, limit: int = 10, *, scope: Scope
    ) -> list[dict[str, Any]]:
        """Case-insensitive text search over chunk content (for debugging).

        Not the live search path. Scoped, and restricted to live documents:
        unscoped it would return the text of every chunk in the
        installation, retired documents included.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot search chunks by text: Database is not connected")

        logger.debug("Searching chunks for text: %s", str(search_text)[:100].replace('\r', '').replace('\n', ' '))
        where, params = scope_predicate(scope, _WORKSPACE_COLUMN)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT d.filename, dc.chunk_index, dc.chunk_text,
                           LENGTH(dc.chunk_text) AS length
                    FROM document_chunks dc
                    JOIN documents d ON dc.document_id = d.id
                    WHERE dc.chunk_text ILIKE %s ESCAPE '\\'
                      AND d.deleted_at IS NULL
                """ + where + " ORDER BY dc.chunk_index LIMIT %s",  # nosec B608  # scope_predicate fragment: literal column, value is %s
                (f'%{escape_sql_like(search_text)}%', *params, limit))
                results = [
                    {
                        'filename': r[0],
                        'chunk_index': r[1],
                        'preview': r[2][:200] + '...' if len(r[2]) > 200 else r[2],
                        'full_text': r[2],
                        'length': r[3],
                    }
                    for r in cursor.fetchall()
                ]
                logger.info(f"Found {len(results)} chunks containing '{search_text}'")
                return results

    def retire_all(self, *, scope: Scope, deleted_by: str | None = None) -> int:
        """Soft-delete every live document in *scope*. Returns how many were retired.

        The reversible half of the retire/destroy split: rows stay, ``deleted_at`` is
        set, and citations still resolve.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot delete documents: Database is not connected")

        where, params = scope_predicate(scope, "workspace_id")
        logger.warning("Retiring all documents in scope %s", scope)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE documents SET deleted_at = NOW(), deleted_by = %s"
                    " WHERE deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (deleted_by, *params),
                )
                retired = cursor.rowcount
                conn.commit()
        logger.info("Retired %s documents", retired)
        return int(retired)

    def purge_all(self) -> int:
        """Hard-delete every *retired* document and its chunks. Irreversible.

        The destroy half, deliberately unreachable from the retire path: it touches
        only documents already soft-deleted, so destroying data is always two
        decisions rather than one. A chunk cited in chunk_stats survives, and keeps
        its document, exactly as the single-document purge behaves.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot purge documents: Database is not connected")

        logger.warning("Purging ALL retired documents and their chunks")
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    DELETE FROM document_chunks dc
                    USING documents d
                    WHERE dc.document_id = d.id
                      AND d.deleted_at IS NOT NULL
                      AND NOT EXISTS (
                          SELECT 1 FROM chunk_stats cs WHERE cs.chunk_id = dc.id
                      )
                    """
                )
                chunks_deleted = cursor.rowcount
                cursor.execute(
                    """
                    DELETE FROM documents d
                    WHERE d.deleted_at IS NOT NULL
                      AND NOT EXISTS (
                          SELECT 1 FROM document_chunks dc WHERE dc.document_id = d.id
                      )
                    """
                )
                docs_deleted = cursor.rowcount
                conn.commit()
        logger.info("Purged %s documents and %s chunks", docs_deleted, chunks_deleted)
        return int(docs_deleted)

    def stale(self, max_age_hours: int, *, scope: Scope) -> list[dict[str, Any]]:
        """Return documents whose last_ingested_at is older than max_age_hours.

        Documents without last_ingested_at fall back to created_at for comparison.
        A global contribution is a copy with no source file to re-read, and is skipped.
        """
        if not self._db.is_connected:
            return []
        # Outside the try: a missing scope is a programming error, not a query failure
        # for the handler below to turn into an empty list.
        scope_sql, scope_params = scope_predicate(scope, "workspace_id")
        try:
            with self._db.get_connection(scope=scope) as conn:
                with conn.cursor() as cursor:
                    sql = f"""
                        SELECT id, filename, workspace_id
                        FROM documents
                        WHERE COALESCE(last_ingested_at, created_at)
                              < NOW() - (INTERVAL '1 hour' * %s)
                          AND deleted_at IS NULL AND contributed_at IS NULL{scope_sql}
                    """  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    params: list[Any] = [max_age_hours, *scope_params]
                    cursor.execute(sql, params)
                    return [
                        {'id': row[0], 'filename': row[1], 'workspace_id': row[2]}
                        for row in cursor.fetchall()
                    ]
        except Exception as exc:  # noqa: BLE001 — a maintenance query; an empty list is the safe answer
            logger.warning(f"get_stale_documents failed: {exc}")
            return []

    def mark_ingested(self, doc_id: int) -> None:
        """Set last_ingested_at = NOW() for the given document after re-ingest."""
        if not self._db.is_connected:
            return
        try:
            with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
                with conn.cursor() as cursor:
                    cursor.execute(
                        "UPDATE documents SET last_ingested_at = NOW() WHERE id = %s",
                        (doc_id,),
                    )
                    conn.commit()
        except Exception as exc:  # noqa: BLE001 — a bookkeeping write; the ingest it belongs to has already succeeded
            logger.warning(f"update_last_ingested_at failed for doc {doc_id}: {exc}")
