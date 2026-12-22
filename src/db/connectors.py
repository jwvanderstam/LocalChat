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
        """Return the sync_interval for a connector (seconds)."""
        if not self._db.is_connected:
            return None
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT sync_interval FROM connectors WHERE id = %s",
                    (connector_id,),
                )
                row = cur.fetchone()
        return int(row[0]) if row else None

    def remove_abandoned(self) -> list[str]:
        """Delete every live connector whose creator lost access; return their ids.

        A connector publishes on its creator's authority, so it goes with the account or
        the membership (CONN-1); a global admin needs no membership. Its sync log cascades,
        and the creator's OAuth tokens go once no connector of theirs is left to spend them.
        Its documents stay and keep its id, by which ``adopt_document`` knows them when the
        connection is made again. A connector older than ``created_by`` names nobody to check.
        """
        if not self._db.is_connected:
            raise DatabaseUnavailableError("Cannot check connector creators: DB not connected")
        with self._db.get_connection(scope=ALL_WORKSPACES) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM connectors c
                    WHERE c.deleted_at IS NULL AND c.created_by IS NOT NULL
                      AND NOT EXISTS (
                          SELECT 1 FROM users u
                          LEFT JOIN workspace_members wm
                                 ON wm.user_id = u.id AND wm.workspace_id = c.workspace_id
                          WHERE u.id = c.created_by AND u.deleted_at IS NULL AND u.is_active
                            AND (u.role = 'admin' OR wm.user_id IS NOT NULL)
                      )
                    RETURNING c.id, c.created_by
                    """
                )
                rows = cur.fetchall()
                if not rows:
                    return []
                cur.execute(
                    """
                    DELETE FROM oauth_tokens t
                    WHERE t.user_id = ANY(%s) AND NOT EXISTS (
                        SELECT 1 FROM connectors c
                        WHERE c.created_by = t.user_id AND c.deleted_at IS NULL
                    )
                    """,
                    ([row[1] for row in rows],),
                )
                conn.commit()
        for connector_id, created_by in rows:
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

    def adopt_document(self, doc_id: int, connector_id: str, *, scope: Scope) -> None:
        """Hand a document whose connector is gone to the one that just synced it.

        Without this, a connection made again could never delete what its predecessor
        brought in. An upload names no connector and is never taken.
        """
        if not self._db.is_connected:
            return
        scope_sql, scope_params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE documents SET source_id = %s WHERE id = %s AND source_id IS NOT NULL "
                    "AND NOT EXISTS (SELECT 1 FROM connectors c "
                    "WHERE c.id::text = documents.source_id AND c.deleted_at IS NULL)"
                    + scope_sql,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (connector_id, doc_id, *scope_params),
                )
                conn.commit()

    def retire_document_by_filename(
        self, filename: str, *, source_id: str, deleted_by: str | None, scope: Scope
    ) -> bool:
        """Soft-delete the document one connector ingested under *filename* in *scope*.

        Matching on the filename alone retired that name in every workspace and in the
        global tier (QP-9 review, R-2); the connector's own id and workspace bound it.
        """
        if not self._db.is_connected:
            return False
        scope_sql, scope_params = scope_predicate(scope, "workspace_id")
        with self._db.get_connection(scope=scope) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE documents SET deleted_at = NOW(), deleted_by = %s "
                    "WHERE filename = %s AND source_id = %s AND deleted_at IS NULL"
                    + scope_sql,  # nosec B608  # scope_predicate fragment: literal column, value is %s
                    (deleted_by, filename, source_id, *scope_params),
                )
                deleted = cur.rowcount > 0
                conn.commit()
        return bool(deleted)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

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
