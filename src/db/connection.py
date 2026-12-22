"""
Database Connection Module
==========================

Manages PostgreSQL connection pooling, pgvector type adapters,
and database/schema initialisation.
"""

import socket
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import numpy as np
import psycopg
from psycopg import sql
from psycopg.adapt import Loader
from psycopg_pool import ConnectionPool

from .. import config
from ..utils.logging_config import get_logger
from ..utils.scope import ALL_WORKSPACES, Scope, scope_predicate
from . import schema

logger = get_logger(__name__)

_PG_TRANSACTION_IDLE = 0    # psycopg TransactionStatus.IDLE
_PG_TRANSACTION_INTRANS = 2  # psycopg TransactionStatus.INTRANS

# Set once, so a pooler that resets every connection produces one line rather than
# one per connection for the life of the process.
_ef_search_warning_issued = False

EF_SEARCH_EXPECTED = "100"

#: Created by migration 0017, granted to the application by 0018. NOLOGIN: reached only
#: by switching into it inside a transaction, never by connecting.
SCOPED_ROLE = "localchat_scoped"

#: The application's login when PG_APP_PASSWORD is set (audit S2, ADR-5). Created and
#: granted at every boot by the owner identity, for the same reason as SCOPED_ROLE: a
#: role is a cluster object that pg_dump does not carry. Not configurable, because
#: migration 0021's transition policy names it.
APP_ROLE = "localchat_app"

#: Row-level security turns vector search from an exact per-workspace scan into the HNSW
#: index filtered afterwards, and a plain filtered HNSW scan returns what survives of
#: ef_search global candidates: 19 of 40 requested on average, as few as 0 (P2-1b-iii
#: benchmark, 10k clustered chunks over five workspaces). Iterative scan keeps walking the
#: index until the LIMIT is met, in exact distance order; ef_search 400 brought overlap
#: with the exact answer to 92% at a 3.8 ms median, against 9.1 ms for the exact scan.
#: Needs pgvector 0.8+; an older one refuses the setting and the transaction fails loudly.
SCOPED_HNSW_ITERATIVE_SCAN = "strict_order"
SCOPED_HNSW_EF_SEARCH = 400


def _apply_scoped_role(cursor: Any) -> None:
    """Make ``localchat_scoped`` exist, reachable by this identity, and able to use every table.

    Run at every boot, not only in a migration. A role is a cluster object, so ``pg_dump``
    never carries it: restore into a new cluster and the database says 0017 ran while the
    role it created does not exist, and every scoped query fails. Re-granting the tables here
    also covers a table a later release adds — which ``ALTER DEFAULT PRIVILEGES`` would too,
    but a dump carrying that cannot be restored by a non-superuser (restore-proof, P2-1b-iii).
    """
    cursor.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{SCOPED_ROLE}') THEN
                CREATE ROLE {SCOPED_ROLE} NOLOGIN;
            END IF;
        END $$;
        """  # nosec B608  # a module constant role name, no input
    )
    # WITH SET TRUE, to the user by name. On PostgreSQL 16 a role's creator holds it with
    # ADMIN but not SET, and a GRANT of a membership that already exists leaves its options
    # as they were — so a plain GRANT changed nothing and SET LOCAL ROLE was refused for any
    # identity that is not a superuser. Scaleway's managed PostgreSQL also refuses the
    # CURRENT_USER specifier in GRANT outright. Compose and CI connect as a superuser, which
    # is why neither ever saw it.
    cursor.execute(
        f"DO $$ BEGIN EXECUTE format('GRANT %I TO %I WITH SET TRUE', '{SCOPED_ROLE}', current_user); END $$;"
    )
    cursor.execute(f"GRANT USAGE ON SCHEMA public TO {SCOPED_ROLE}")
    cursor.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {SCOPED_ROLE}")
    cursor.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {SCOPED_ROLE}")


def _apply_app_role(cursor: Any, password: str) -> None:
    """Make ``localchat_app`` exist, log in with *password*, and use every table without owning one."""
    cursor.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN;
            END IF;
        END $$;
        """  # nosec B608  # a module constant role name, no input
    )
    # A literal, not a bind parameter: ALTER ROLE is a utility statement and takes none.
    # Only LOGIN and PASSWORD are set. Naming NOSUPERUSER here would need superuser rights
    # a managed database's owner does not have; the attributes are checked below instead.
    cursor.execute(
        sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
            sql.Identifier(APP_ROLE), sql.Literal(password)
        )
    )
    cursor.execute(
        "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = %s",
        (APP_ROLE,),
    )
    row = cursor.fetchone()
    if row is None or any(row):
        raise RuntimeError(
            f"{APP_ROLE} exists with superuser, BYPASSRLS, CREATEROLE or CREATEDB; "
            "remove those attributes, or every guarantee it exists for is void"
        )
    cursor.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(config.PG_DB), sql.Identifier(APP_ROLE)
        )
    )
    cursor.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    cursor.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    cursor.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    # WITH SET TRUE, as for the owner in _apply_scoped_role: without it SET LOCAL ROLE is
    # refused and every scoped query fails.
    cursor.execute(f"GRANT {SCOPED_ROLE} TO {APP_ROLE} WITH SET TRUE")


def _configure_connection(conn: Any) -> None:
    register_vector_types(conn)
    if conn.info.transaction_status != _PG_TRANSACTION_IDLE:
        conn.rollback()
    # Set session GUCs once per connection — avoids a round-trip on every query.
    # ef_search=100 covers max(top_k*2, 100) for all callers; going above
    # ef_construction (64) is capped by the index but never hurts correctness.
    conn.autocommit = True
    with conn.cursor() as _cur:
        _cur.execute("SET hnsw.ef_search = 100")
    conn.autocommit = False
    _warn_if_ef_search_did_not_stick(conn)


def _enter_scope(conn: Any, workspace_id: str) -> None:
    """Restrict the transaction *conn* is about to open to *workspace_id* (ADR-5)."""
    # An autocommit connection makes every statement its own transaction, so both
    # settings below would lapse before the query they exist for. Refuse rather than
    # run unenforced while looking enforced.
    if conn.autocommit is True:
        raise RuntimeError("a scoped transaction needs autocommit off")
    scope_predicate(workspace_id, "workspace_id")  # refuses "", as every scoped query does
    with conn.cursor() as cur:
        cur.execute(f"SET LOCAL ROLE {SCOPED_ROLE}")
        # set_config, not SET LOCAL: SET takes no bind parameter, so writing it would mean
        # interpolating the one value that decides what the caller can see.
        cur.execute("SELECT set_config('app.workspace_id', %s, true)", (workspace_id,))
        cur.execute(f"SET LOCAL hnsw.iterative_scan = {SCOPED_HNSW_ITERATIVE_SCAN}")
        cur.execute(f"SET LOCAL hnsw.ef_search = {SCOPED_HNSW_EF_SEARCH}")


def _enter_all_workspaces(conn: Any) -> None:
    """Mark the transaction *conn* is about to open as deliberately installation-wide.

    Migration 0022's policy admits such a transaction on every protected table; nothing
    else does once QP-5 drops 0021. Transaction-local like a workspace scope, so it ends
    at commit or rollback and a pooled connection cannot carry it into the next request.
    """
    if conn.autocommit is True:
        raise RuntimeError("an all-workspaces transaction needs autocommit off")
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('app.all_workspaces', 'on', true)")


def _warn_if_ef_search_did_not_stick(conn: Any) -> None:
    """Check that ``SET hnsw.ef_search`` survived a transaction boundary.

    ``configure_connection`` sets the GUC once per physical connection and every
    later query relies on it persisting — a *session*-level assumption. Behind a
    transaction-pooling proxy (Scaleway's Serverless SQL Database, or pgbouncer in
    transaction mode) a client's transactions are not guaranteed the same server
    connection, so the setting is absent on whichever ones never carried it.
    Nothing fails: HNSW search silently runs at the server default instead of 100,
    and recall drops with no error anywhere. Reading it back in a separate
    transaction is what turns that into a signal.

    **A passing read-back is not a clean bill of health.** pgbouncer in transaction
    mode does not *reset* session state, it leaks it between clients, so this check
    can pass on the one server connection that happens to carry the setting while
    later queries still degrade. Behind a pooler, confirm with ``SHOW
    hnsw.ef_search`` on a live connection under load. (This paragraph used to say
    the pooler resets session state; DEPLOYMENT_SCALEWAY.md §4 corrected that
    mechanism and the correction never reached this docstring.)
    """
    global _ef_search_warning_issued
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW hnsw.ef_search")
            row = cur.fetchone()
        conn.rollback()
    except psycopg.Error as e:
        # Not fatal: the pool is usable either way, and refusing to start over a
        # diagnostic would be worse than the degradation it warns about.
        logger.debug(f"Could not read hnsw.ef_search back: {e}")
        return

    observed = str(row[0]) if row else None
    if observed == EF_SEARCH_EXPECTED or _ef_search_warning_issued:
        return

    _ef_search_warning_issued = True
    logger.warning(
        f"hnsw.ef_search did not survive a transaction boundary "
        f"(set to {EF_SEARCH_EXPECTED}, reads back as {observed!r}). Vector search "
        f"will run at the server default and retrieval recall will be lower than "
        f"configured, with no other symptom. This is what a transaction-pooling "
        f"proxy does to session state — see docs/DEPLOYMENT.md."
    )


def owner_connection_kwargs() -> dict[str, Any]:
    """How the schema's owner connects: this module at boot, and ``migrations/env.py``."""
    return {
        "host": config.PG_HOST,
        "port": config.PG_PORT,
        "user": config.PG_USER,
        "password": config.PG_PASSWORD,
        "dbname": config.PG_DB,
        "sslmode": config.PG_SSLMODE,
    }


def _open_pool(conn_kwargs: dict) -> ConnectionPool:
    return ConnectionPool(
        kwargs=conn_kwargs,
        min_size=config.DB_POOL_MIN_CONN,
        max_size=config.DB_POOL_MAX_CONN,
        timeout=5,
        configure=_configure_connection,
        # Without this the pool hands out connections the server has
        # already dropped, and every request that gets one fails until
        # the pool happens to recycle it. A managed database that scales
        # to zero makes that a daily event rather than a rare one, but
        # `docker compose restart db` reproduces it just as well.
        # check_connection sends an empty statement — one round-trip with
        # no query to parse — and a connection that fails it is discarded
        # and replaced before the caller ever sees it.
        check=ConnectionPool.check_connection,
    )


# ============================================================================
# CUSTOM EXCEPTIONS
# ============================================================================

class DatabaseUnavailableError(Exception):
    """
    Raised when database operations are attempted without an active connection.

    This occurs when the application is running in degraded mode
    (PostgreSQL unavailable).
    """
    pass


class NotRetiredError(Exception):
    """A purge named a row that is missing, or still live: Destroy follows Retire (R-9)."""

    def __init__(self, table: str, *, missing: bool) -> None:
        super().__init__(f"{table} row is {'missing' if missing else 'not retired'}")
        self.missing = missing


def require_retired(cur: Any, table: str, row_id: object) -> None:
    """Lock the row and refuse unless it is retired, inside the purge's own transaction.

    Locking it means a restore cannot slip in between this check and the DELETE.
    """
    cur.execute(
        sql.SQL("SELECT deleted_at IS NOT NULL FROM {} WHERE id = %s FOR UPDATE").format(sql.Identifier(table)),
        (row_id,),
    )
    row = cur.fetchone()
    if row is None or not row[0]:
        raise NotRetiredError(table, missing=row is None)


# ============================================================================
# PGVECTOR TYPE ADAPTERS FOR PSYCOPG3
# ============================================================================

class VectorLoader(Loader):
    """Loader for pgvector vector type."""

    def load(self, data: Any) -> list[float]:
        if isinstance(data, memoryview):
            data = bytes(data)
        if isinstance(data, bytes):
            data = data.decode('utf-8')
        data_str = data.strip()
        if data_str.startswith('[') and data_str.endswith(']'):  # type: ignore[union-attr]
            data_str = data_str[1:-1]
            if data_str:
                return [float(x) for x in data_str.split(',')]  # type: ignore[union-attr]
        return []


def register_vector_types(conn) -> None:
    """Register pgvector type adapters for a connection."""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT oid FROM pg_type WHERE typname = 'vector'")
            result = cur.fetchone()
            if result:
                vector_oid = result[0]
                # Only the loader is registered. A dumper registered for `list`
                # applied to *every* list parameter, and its float() conversion
                # then raised ValueError on any list[str] — breaking `= ANY(%s)`
                # everywhere: the document filename filter and source_ids. Nothing needs the
                # dumper: every embedding is serialised by _embedding_to_pg_array() and passed
                # to an explicit %s::vector cast, so no raw list reaches psycopg as a vector.
                conn.adapters.register_loader(vector_oid, VectorLoader)
                logger.debug(f"Registered pgvector type adapters (OID: {vector_oid})")
            else:
                logger.warning("pgvector type 'vector' not found in database")
    except Exception:
        logger.exception("Failed to register vector type adapters")


# ============================================================================
# DATABASE CONNECTION CLASS
# ============================================================================

class DatabaseConnection:
    """
    Manages the PostgreSQL connection pool and schema initialisation.

    Attributes:
        connection_pool: psycopg connection pool
        is_connected: Connection status flag
    """

    def __init__(self) -> None:
        self.connection_pool: ConnectionPool | None = None
        self.is_connected: bool = False
        self._conn_kwargs: dict[str, Any] = {}
        logger.info("Database manager initialized")

    @staticmethod
    def check_server_availability(host: str, port: int, timeout: float = 2.0) -> tuple[bool, str]:
        """Fast TCP check that PostgreSQL is reachable before attempting a full connection."""
        logger.debug(f"Checking if PostgreSQL server is available at {host}:{port}")
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            result = sock.connect_ex((host, port))
            if result == 0:
                logger.debug(f"PostgreSQL server is reachable at {host}:{port}")
                return True, f"PostgreSQL server is reachable at {host}:{port}"
            error_msg = (
                f"PostgreSQL server is NOT reachable at {host}:{port}\n"
                "  Please ensure:\n"
                "     1. PostgreSQL is installed\n"
                "     2. PostgreSQL service is running\n"
                f"     3. Server is listening on {host}:{port}\n"
                "  Quick fix:\n"
                "     - Windows: Start 'postgresql-x64-XX' service in Services\n"
                "     - Linux: sudo systemctl start postgresql\n"
                "     - macOS: brew services start postgresql\n"
                "     - Docker: docker start postgres-container"
            )
            logger.error(error_msg)
            return False, error_msg
        except socket.gaierror:
            error_msg = (
                f"Cannot resolve hostname '{host}'\n"
                "  Check your database configuration in config.py\n"
                f"  Current setting: PG_HOST = '{host}'"
            )
            logger.error(error_msg)
            return False, error_msg
        except TimeoutError:
            error_msg = (
                f"Connection to PostgreSQL at {host}:{port} timed out\n"
                "  Server may be unresponsive or firewalled\n"
                "  Check network connectivity and firewall rules"
            )
            logger.error(error_msg)
            return False, error_msg
        except Exception as e:
            error_msg = f"Unexpected error checking PostgreSQL availability: {str(e)}"
            logger.exception(error_msg)
            return False, error_msg
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    @staticmethod
    def _embedding_to_pg_array(embedding: list[float] | np.ndarray) -> str:
        """Convert a Python list/numpy array to a PostgreSQL vector literal."""
        if isinstance(embedding, np.ndarray):
            embedding = embedding.tolist()
        values_str = ','.join(f'{float(v):.6g}' for v in embedding)
        return f'[{values_str}]'

    def initialize(self) -> tuple[bool, str]:
        """Open the pool on a schema at head, creating the database if it does not exist.

        Returns ``(False, reason)`` when the database cannot be reached, which the
        application may survive in degraded mode. A migration that fails, or a scoped role
        that cannot be granted, raises instead: there is no degraded mode without
        row-level security.
        """
        available, message = self.check_server_availability(config.PG_HOST, config.PG_PORT, timeout=3.0)
        if not available:
            self.is_connected = False
            logger.error("PostgreSQL server is not available")
            return False, message

        self._conn_kwargs = owner_connection_kwargs()
        try:
            self._prepare_database()
            self.connection_pool = _open_pool(self._conn_kwargs)
        except Exception as e:
            self.is_connected = False
            logger.exception("Database connection failed")
            return False, f"Database connection failed: {e}"

        # Before the chain as well as after it: a dump carries no roles, and 0018 grants
        # one that a restored database has already recorded as created. After it, because
        # a migration can add a table the role has no grant on yet.
        self.ensure_scoped_role()
        schema.migrate()
        self.ensure_scoped_role()
        self.is_connected = True
        return True, "Database connection established"

    def _prepare_database(self) -> None:
        """Create the database if it is missing, then the pgvector extension.

        Both before the pool: every connection it opens looks up the ``vector`` type.
        """
        try:
            conn = psycopg.connect(**self._conn_kwargs, autocommit=True)
        except psycopg.OperationalError as e:
            if "does not exist" not in str(e) or "database" not in str(e):
                raise
            self._create_database()
            conn = psycopg.connect(**self._conn_kwargs, autocommit=True)
        with conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

    def _create_database(self) -> None:
        """Create the configured database from the server's ``postgres`` one."""
        logger.info("Database %s does not exist; creating it", config.PG_DB)
        with psycopg.connect(**{**owner_connection_kwargs(), "dbname": "postgres"}, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(config.PG_DB)))

    def ensure_app_role(self) -> None:
        """Create or update ``localchat_app`` from PG_APP_PASSWORD; call as the owner, after migrations."""
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                _apply_app_role(cursor, config.PG_APP_PASSWORD)

    def use_app_identity(self) -> None:
        """Replace the owner's pool with one that logs in as ``localchat_app``.

        The owner identity is needed only to build the schema at boot. Every request after
        this runs as a role that cannot run DDL or reach the server's filesystem, so a SQL
        injection is bounded by DML on these tables (audit S2).
        """
        app_kwargs = {**self._conn_kwargs, "user": APP_ROLE, "password": config.PG_APP_PASSWORD}
        if self.connection_pool is not None:
            self.connection_pool.close(timeout=5)
        self.connection_pool = _open_pool(app_kwargs)
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
        if row is None or row[0] != APP_ROLE or row[1]:
            raise RuntimeError(f"the pool did not come up as a non-superuser {APP_ROLE}: {row!r}")
        logger.info("[DB] Requests run as %s from here on", APP_ROLE)

    def ensure_scoped_role(self) -> None:
        """Re-apply the scoped role's grants; call after migrations, which may add tables."""
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                _apply_scoped_role(cursor)

    @contextmanager
    def get_connection(
        self, *, scope: Scope | None = None
    ) -> Generator[psycopg.Connection, None, None]:
        """
        Yield a connection from the pool.

        Commits on clean exit, rolls back on exception, always returns
        the connection to the pool.

        ``scope`` is the workspace the transaction is restricted to (ADR-5). A workspace
        id switches the transaction into ``localchat_scoped`` with ``app.workspace_id`` set,
        so the row-level security policies from migration 0017 refuse every other
        workspace's rows even if the query forgot to. Both settings are transaction-local:
        they end at commit or rollback, so a pooled connection cannot carry one request's
        scope into the next. ``ALL_WORKSPACES`` stays on the pool's own identity and sets
        ``app.all_workspaces``, which migration 0022's policy admits. ``None`` sets nothing,
        and since migration 0023 forces row-level security, it reads no rows from the ten
        protected tables.

        Raises:
            DatabaseUnavailableError: If the connection pool is not initialised.
        """
        if not self.connection_pool:
            raise DatabaseUnavailableError(
                "Database is not available. PostgreSQL connection was not established. "
                "Please ensure PostgreSQL is running and accessible."
            )
        connection = self.connection_pool.getconn()
        try:
            if isinstance(scope, str):
                _enter_scope(connection, scope)
            elif scope is ALL_WORKSPACES:
                _enter_all_workspaces(connection)
            yield connection
            if connection.info.transaction_status == _PG_TRANSACTION_INTRANS:
                connection.commit()
        except Exception as e:
            connection.rollback()
            logger.debug(f"Transaction rolled back: {e}")
            raise
        finally:
            self.connection_pool.putconn(connection)

    def close(self) -> None:
        """Close all connections in the pool gracefully."""
        if self.connection_pool:
            try:
                logger.info("Closing database connection pool...")
                self.connection_pool.close(timeout=2)
                logger.info("Connection pool closed successfully")
            except Exception as e:  # noqa: BLE001 — shutdown path; a pool that will not close cleanly must not raise out of the exit handler
                logger.warning(f"Error closing connection pool: {e}", exc_info=True)
            finally:
                self.is_connected = False
                self.connection_pool = None
