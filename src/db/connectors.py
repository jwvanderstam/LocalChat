"""
Connectors Repository
=====================

CRUD operations for the ``connectors`` and ``connector_sync_log`` tables,
plus the helpers called by ``SyncWorker`` during each sync cycle.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from ..utils.logging_config import get_logger
from ..utils.scope import ALL_WORKSPACES, Scope, scope_predicate
from .connection import DatabaseConnection, DatabaseUnavailableError, require_retired

logger = get_logger(__name__)

# Which connector types spend which provider's OAuth token.
_TYPES_BY_PROVIDER = {"google": ["google_drive"], "microsoft": ["onedrive", "sharepoint"]}

# A creator keeps a connector with a live account that is a global admin's or a member's of
# the connector's workspace (CONN-1). A deactivated account can come back, so ``interval``
# pauses its connectors instead.
_CREATOR_LOST_ACCESS = """
    c.deleted_at IS NULL AND c.created_by IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM users u
        LEFT JOIN workspace_members wm
               ON wm.user_id = u.id AND wm.workspace_id = c.workspace_id
        WHERE u.id = c.created_by AND u.deleted_at IS NULL
          AND (u.role = 'admin' OR wm.user_id IS NOT NULL)
    )
"""

_WORKSPACE = "d.workspace_id"

# The documents a connector answers for: its own, and those of a connector that is gone.
# A document without ``source_item`` is known by its name.
_OWN_OR_ORPHANED = """
    d.deleted_at IS NULL AND (d.source_id = %s OR (d.source_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM connectors c WHERE c.id::text = d.source_id AND c.deleted_at IS NULL)))
"""
_SAME_ITEM = """
    (d.metadata ->> 'source_item' = %s OR (d.metadata ->> 'source_item' IS NULL AND d.filename = %s))
"""


class ConnectorsRepository:
    """Connectors, their sync log, and the documents a sync removes."""

    def __init__(self, db: DatabaseConnection) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def create(
        self,
        connector_type: str,
        display_name: str,
        config: dict[str, Any],
        workspace_id: str | None = None,
        sync_interval: int = 900,
        created_by: str | None = None,
    ) -> str:
        """Insert a new connector row and return its UUID string.

        *created_by* is the only source of the identity whose OAuth token the
        connector may spend (BUG-4); it is never taken from client config.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot create connector: DB not connected")
        from psycopg.types.json import Jsonb
        connector_id = str(uuid.uuid4())
        with self._db.get_connection(scope=workspace_id or ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO connectors
                        (id, workspace_id, connector_type, display_name, config,
                         sync_interval, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (connector_id, workspace_id, connector_type,
                     display_name, Jsonb(config), sync_interval, created_by),
                )
                conn.commit()
        logger.info(f"[Connectors] Created {connector_type} connector id={connector_id}")
        return connector_id

    def get(self, connector_id: str, *, scope: Scope) -> dict[str, Any] | None:
        """Return connector row dict, or None when there is none in scope.

        A connector's config holds the credentials and paths it syncs, so reading one
        from another workspace is a disclosure, not just a listing (C2).
        """
        if not self._db.is_connected:
            return None
        where, params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, workspace_id, connector_type, display_name, config, "
                    "enabled, sync_interval, last_sync_at, last_error, created_at, created_by "
                    "FROM connectors WHERE id = %s AND deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (connector_id, *params),
                )
                row = cur.fetchone()
        return _row_to_connector(row) if row else None

    def list_all(
        self,
        enabled_only: bool = False,
        *,
        scope: Scope,
    ) -> list[dict[str, Any]]:
        """Return the live connectors in *scope*, optionally only the enabled ones."""
        if not self._db.is_connected:
            return []
        scope_sql, params = scope_predicate(scope, "workspace_id")
        where = f"WHERE deleted_at IS NULL{scope_sql}"
        if enabled_only:
            where += " AND enabled = true"
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT id, workspace_id, connector_type, display_name, config, "
                    f"enabled, sync_interval, last_sync_at, last_error, created_at, created_by "
                    f"FROM connectors {where} ORDER BY created_at",  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    params,
                )
                return [_row_to_connector(r) for r in cur.fetchall()]

    def update(self, connector_id: str, *, scope: Scope, **fields: Any) -> bool:
        """Update editable connector fields. Returns True if a row was changed."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot update connector: DB not connected")
        allowed = {"display_name", "config", "enabled", "sync_interval", "workspace_id"}
        sets: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "config":
                from psycopg.types.json import Jsonb
                value = Jsonb(value)
            sets.append(f"{key} = %s")
            params.append(value)
        if not sets:
            return False
        params.append(connector_id)
        where, scope_params = scope_predicate(scope, "workspace_id")
        params.extend(scope_params)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE connectors SET {', '.join(sets)}"
                    " WHERE id = %s AND deleted_at IS NULL" + where,  # nosec B608  # SET list from a fixed column whitelist; values are %s
                    params,
                )
                updated = cur.rowcount > 0
                conn.commit()
        return bool(updated)

    def retire(
        self, connector_id: str, deleted_by: str | None = None, *, scope: Scope
    ) -> bool:
        """Soft-delete a connector. Returns True if a live row was retired."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot delete connector: DB not connected")
        where, params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE connectors SET deleted_at = NOW(), deleted_by = %s "
                    "WHERE id = %s AND deleted_at IS NULL" + where,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (deleted_by, connector_id, *params),
                )
                deleted = cur.rowcount > 0
                conn.commit()
        return bool(deleted)

    def purge(self, connector_id: str) -> bool:
        """Hard-delete a soft-deleted connector if it has no live synced documents.

        Returns False when blocked; True on success.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot purge connector: DB not connected")
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                require_retired(cur, "connectors", connector_id)
                cur.execute(
                    "SELECT 1 FROM documents WHERE source_id = %s AND deleted_at IS NULL LIMIT 1",
                    (connector_id,),
                )
                if cur.fetchone():
                    return False
                cur.execute("DELETE FROM connectors WHERE id = %s", (connector_id,))
                deleted = cur.rowcount > 0
                conn.commit()
        return bool(deleted)

    # ------------------------------------------------------------------
    # SyncWorker helpers
    # ------------------------------------------------------------------

    def interval(self, connector_id: str) -> int | None:
        """The connector's sync interval in seconds, or None when it may not sync now.

        None for a connector that is gone, whose workspace is retired or whose creator is
        deactivated: the last two can be undone, so the connector waits.
        """
        if not self._db.is_connected:
            return None
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.sync_interval FROM connectors c
                    LEFT JOIN workspaces w ON w.id = c.workspace_id
                    LEFT JOIN users u ON u.id = c.created_by
                    WHERE c.id = %s AND c.deleted_at IS NULL AND w.deleted_at IS NULL
                      AND u.is_active IS NOT FALSE
                    """,
                    (connector_id,),
                )
                row = cur.fetchone()
        return int(row[0]) if row else None

    def remove_abandoned(self) -> list[str]:
        """Delete every live connector whose creator lost access; return their ids.

        A connector publishes on its creator's authority, so it goes with the account or
        the membership (CONN-1). Its sync log cascades. Its documents stay and keep its id,
        by which ``find_document`` knows them when the connection is made again. A
        connector older than ``created_by`` names nobody to check.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot check connector creators: DB not connected")
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                # Locked first and checked again in the DELETE, whose snapshot is newer: access
                # given back while this waited for a row must save the connector.
                cur.execute(
                    f"SELECT c.id FROM connectors c WHERE {_CREATOR_LOST_ACCESS} FOR UPDATE"  # nosec B608  # constant fragment
                )
                candidates = [row[0] for row in cur.fetchall()]
                if not candidates:
                    return []
                cur.execute(
                    f"DELETE FROM connectors c WHERE c.id = ANY(%s) AND {_CREATOR_LOST_ACCESS} "  # nosec B608  # constant fragment
                    "RETURNING c.id, c.created_by, c.connector_type",
                    (candidates,),
                )
                rows = cur.fetchall()
                for _, created_by, connector_type in rows:
                    _remove_unspent_tokens(cur, created_by, connector_type)
                conn.commit()
        for connector_id, created_by, _ in rows:
            logger.warning(
                f"[Connectors] Removed connector {connector_id}: its creator {created_by} lost access"
            )
        return [str(row[0]) for row in rows]

    def set_sync_status(
        self,
        connector_id: str,
        error: str | None = None,
    ) -> None:
        """Update last_sync_at and last_error after a sync cycle."""
        if not self._db.is_connected:
            return
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE connectors SET last_sync_at = %s, last_error = %s WHERE id = %s",
                    (datetime.now(UTC), error, connector_id),
                )
                conn.commit()

    def start_sync_log(self, connector_id: str) -> int | None:
        """Insert a started sync log row and return its id."""
        if not self._db.is_connected:
            return None
        with self._db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO connector_sync_log (connector_id) VALUES (%s) RETURNING id",
                    (connector_id,),
                )
                row = cur.fetchone()
                conn.commit()
        return int(row[0]) if row else None

    def finish_sync_log(
        self,
        log_id: int | None,
        counts: dict[str, int],
        error: str | None = None,
    ) -> None:
        """Mark a sync log row as finished."""
        if not self._db.is_connected or log_id is None:
            return
        with self._db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE connector_sync_log
                       SET finished_at = %s,
                           files_added = %s,
                           files_updated = %s,
                           files_deleted = %s,
                           error = %s
                     WHERE id = %s
                    """,
                    (
                        datetime.now(UTC),
                        counts.get("added", 0),
                        counts.get("updated", 0),
                        counts.get("deleted", 0),
                        error,
                        log_id,
                    ),
                )
                conn.commit()

    def sync_history(
        self, connector_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return recent sync log entries for a connector."""
        if not self._db.is_connected:
            return []
        with self._db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, started_at, finished_at,
                           files_added, files_updated, files_deleted, error
                    FROM connector_sync_log
                    WHERE connector_id = %s
                    ORDER BY started_at DESC
                    LIMIT %s
                    """,
                    (connector_id, limit),
                )
                rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "started_at": r[1].isoformat() if r[1] else None,
                "finished_at": r[2].isoformat() if r[2] else None,
                "files_added": r[3],
                "files_updated": r[4],
                "files_deleted": r[5],
                "error": r[6],
            }
            for r in rows
        ]

    def find_document(
        self, connector_id: str, source_item: str, name: str, *, scope: Scope
    ) -> str | None:
        """The filename of the live document this source item was synced into, or None.

        Finds the connector's own documents and those of one that is gone, never an upload
        or a document of another live connector.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot look up a synced document: DB not connected")
        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT d.filename FROM documents d WHERE {_OWN_OR_ORPHANED} AND {_SAME_ITEM}"  # nosec B608  # constant fragments
                    + scope_sql
                    + " ORDER BY d.metadata ->> 'source_item' NULLS LAST, d.source_id = %s DESC LIMIT 1",
                    (connector_id, source_item, name, *scope_params, connector_id),
                )
                row = cur.fetchone()
        return str(row[0]) if row else None

    def rename_document(self, connector_id: str, name: str, new_name: str, *, scope: Scope) -> None:
        """Rename a synced document whose file was renamed at the source."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot rename a synced document: DB not connected")
        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE documents d SET filename = %s "
                    f"WHERE d.filename = %s AND {_OWN_OR_ORPHANED}" + scope_sql,  # nosec B608  # constant fragment
                    (new_name, name, connector_id, *scope_params),
                )
                conn.commit()

    def claim_document(
        self, doc_id: int, connector_id: str, source_item: str, *, scope: Scope
    ) -> None:
        """Record which connector and source item a synced document belongs to."""
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot claim a synced document: DB not connected")
        from psycopg.types.json import Jsonb
        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE documents d SET source_id = %s, "
                    "metadata = COALESCE(d.metadata, '{}'::jsonb) || %s "
                    f"WHERE d.id = %s AND {_OWN_OR_ORPHANED}" + scope_sql,  # nosec B608  # constant fragments
                    (connector_id, Jsonb({"source_item": source_item}), doc_id, connector_id,
                     *scope_params),
                )
                conn.commit()

    def retire_document(
        self, source_item: str, name: str, *, source_id: str, deleted_by: str | None, scope: Scope
    ) -> bool:
        """Soft-delete the document one connector synced from *source_item* in *scope*.

        Matching on the filename alone retired that name in every workspace and in the
        global tier (QP-9 review, R-2); the connector's own id and workspace bound it.
        """
        if not self._db.is_connected:
            return False
        scope_sql, scope_params = scope_predicate(scope, _WORKSPACE)
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE documents d SET deleted_at = NOW(), deleted_by = %s "
                    f"WHERE d.source_id = %s AND d.deleted_at IS NULL AND {_SAME_ITEM}"  # nosec B608  # constant fragment
                    + scope_sql,
                    (deleted_by, source_id, source_item, name, *scope_params),
                )
                deleted = cur.rowcount > 0
                conn.commit()
        return bool(deleted)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _remove_unspent_tokens(cur: Any, user_id: Any, connector_type: str) -> None:  # Any: psycopg cursor and UUID
    """Delete the token a removed connector spent, unless another connector still does.

    A retired account keeps none.
    """
    cur.execute(
        "DELETE FROM oauth_tokens t USING users u WHERE t.user_id = %s AND u.id = t.user_id "
        "AND u.deleted_at IS NOT NULL",
        (user_id,),
    )
    for provider, types in _TYPES_BY_PROVIDER.items():
        if connector_type in types:
            cur.execute(
                """
                DELETE FROM oauth_tokens t WHERE t.user_id = %s AND t.provider = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM connectors c WHERE c.created_by = t.user_id
                         AND c.connector_type = ANY(%s) AND c.deleted_at IS NULL)
                """,
                (user_id, provider, types),
            )


def _row_to_connector(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "workspace_id": str(row[1]) if row[1] else None,
        "connector_type": row[2],
        "display_name": row[3],
        "config": dict(row[4]) if row[4] else {},
        "enabled": row[5],
        "sync_interval": row[6],
        "last_sync_at": row[7].isoformat() if row[7] else None,
        "last_error": row[8],
        "created_at": row[9].isoformat() if row[9] else None,
        "created_by": str(row[10]) if len(row) > 10 and row[10] else None,
    }
