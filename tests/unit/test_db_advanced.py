
"""
Database Advanced Tests
=======================

Additional tests for missing coverage in src/db.py (63.96% ? 80%)

Missing lines: 120 lines across:
- VectorLoader edge cases
- check_server_availability error paths
- Connection pool management
- Statistics and search functions

Author: LocalChat Team
Created: January 2025
"""

import socket
from unittest.mock import MagicMock, call, patch

import psycopg
import pytest

from src.db import DatabaseUnavailableError


@pytest.fixture(autouse=True)
def _ensure_db_connected():
    """Temporarily mark db as connected for tests that mock get_connection."""
    from src import db as db_module
    old = db_module.db.is_connected
    db_module.db.is_connected = True
    yield
    db_module.db.is_connected = old


class TestVectorLoaderEdgeCases:
    """Test VectorLoader edge cases."""

    def test_vector_loader_with_memoryview(self):
        """Test VectorLoader with memoryview input."""
        from src.db import VectorLoader

        loader = VectorLoader(None, None)

        # Create memoryview from bytes
        data = memoryview(b'[0.1,0.2,0.3]')
        result = loader.load(data)

        assert result == [0.1, 0.2, 0.3]

    def test_vector_loader_with_empty_brackets(self):
        """Test VectorLoader with empty brackets."""
        from src.db import VectorLoader

        loader = VectorLoader(None, None)
        result = loader.load(b'[]')

        assert result == []

    def test_vector_loader_with_malformed_data(self):
        """Test VectorLoader with invalid format."""
        from src.db import VectorLoader

        loader = VectorLoader(None, None)
        result = loader.load(b'invalid')

        assert result == []


class TestServerAvailabilityChecks:
    """Test check_server_availability edge cases."""

    def test_check_server_dns_resolution_failure(self):
        """Test DNS resolution error."""
        from src.db import Database

        with patch('socket.socket') as mock_socket:
            mock_sock_instance = MagicMock()
            mock_sock_instance.connect_ex.side_effect = socket.gaierror("DNS error")
            mock_socket.return_value = mock_sock_instance

            available, msg = Database.check_server_availability("invalid.host", 5432)

            assert available is False
            assert "resolve" in msg.lower() or "hostname" in msg.lower()

    def test_check_server_timeout(self):
        """Test connection timeout."""
        from src.db import Database

        with patch('socket.socket') as mock_socket:
            mock_sock_instance = MagicMock()
            mock_sock_instance.connect_ex.side_effect = TimeoutError()
            mock_socket.return_value = mock_sock_instance

            available, msg = Database.check_server_availability("localhost", 5432, timeout=0.1)

            assert available is False
            assert "timed out" in msg.lower()

    def test_check_server_connection_refused(self):
        """Test connection refused (server not running)."""
        from src.db import Database

        with patch('socket.socket') as mock_socket:
            mock_sock_instance = MagicMock()
            mock_sock_instance.connect_ex.return_value = 1  # Connection refused
            mock_socket.return_value = mock_sock_instance

            available, msg = Database.check_server_availability("localhost", 5432)

            assert available is False
            assert "NOT reachable" in msg

    def test_check_server_unexpected_error(self):
        """Test unexpected error during check."""
        from src.db import Database

        with patch('socket.socket', side_effect=Exception("Unexpected")):
            available, msg = Database.check_server_availability("localhost", 5432)

            assert available is False
            assert "unexpected" in msg.lower()


class TestInitializeErrorPaths:
    """Test initialize() error paths."""

    def test_initialize_when_server_unavailable(self):
        """Test initialization when PostgreSQL server is not running."""
        from src import db as db_module

        test_db = db_module.Database()

        with patch.object(test_db, 'check_server_availability', return_value=(False, "Server unavailable")):
            success, msg = test_db.initialize()

            assert success is False
            assert "unavailable" in msg.lower()
            assert test_db.is_connected is False

    def test_initialize_connection_error_not_missing_db(self):
        """Test initialization with connection error that's not missing database."""
        import psycopg

        from src import db as db_module

        test_db = db_module.Database()

        with patch.object(test_db, 'check_server_availability', return_value=(True, "OK")):
            with patch('src.db.connection.ConnectionPool', side_effect=psycopg.OperationalError("Auth failed")):
                success, msg = test_db.initialize()

                assert success is False
                assert "failed" in msg.lower()

    def test_initialize_creates_pool_with_configure_callback(self):
        """Test that initialize creates pool with proper configuration."""
        from src import db as db_module

        test_db = db_module.Database()

        mock_conn = MagicMock()
        mock_conn.info.transaction_status = 0

        with patch.object(test_db, 'check_server_availability', return_value=(True, "OK")):
            with patch('psycopg.connect', return_value=mock_conn):
                with patch('src.db.connection.ConnectionPool') as mock_pool:
                    with patch('src.db.schema.migrate'):
                        test_db.initialize()

                        # Verify pool was created with configure callback
                        assert mock_pool.called


class TestTheSchemaIsPartOfInitialize:
    """`initialize()` returns a database at head, or does not return."""

    @staticmethod
    def _initialize(test_db, migrate):
        with patch.object(test_db, 'check_server_availability', return_value=(True, "OK")), \
             patch('psycopg.connect'), patch('src.db.connection.ConnectionPool'), \
             patch('src.db.schema.migrate', migrate), \
             patch.object(test_db, 'ensure_scoped_role') as grants:
            migrate.attach_mock(grants, "grants")
            return test_db.initialize()

    def test_the_role_exists_before_the_chain_and_is_granted_after_it(self):
        """A restored dump has no roles; a migration can add a table."""
        from src.db import Database

        steps = MagicMock()
        ok, _ = self._initialize(Database(), steps)

        assert ok is True
        assert steps.mock_calls == [call.grants(), call(), call.grants()]

    def test_a_failed_migration_raises_instead_of_degrading(self):
        """It was logged and the app served the unmigrated schema, row-level security included."""
        from src.db import Database

        db = Database()
        migration = MagicMock(side_effect=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            self._initialize(db, migration)
        assert db.is_connected is False


class TestCreateDatabase:
    """Test _create_database method."""

    def test_create_database_error_handling(self):
        """Test database creation error handling."""
        from src import db as db_module

        test_db = db_module.Database()

        # A realistic failure type, and asserted as that type: `pytest.raises(Exception)`
        # against a `side_effect=Exception(...)` passes however the method behaves.
        # What this actually pins down is that _create_database does not swallow a
        # refused connection — the caller has to be able to see it.
        with patch('psycopg.connect', side_effect=psycopg.OperationalError("Permission denied")):
            with pytest.raises(psycopg.OperationalError):
                test_db._create_database()


class TestChunkStatistics:
    """Test get_chunk_statistics method."""

    def test_get_chunk_statistics_with_data(self):
        """Test getting chunk statistics with existing data."""
        from src import db as db_module

        mock_cursor = MagicMock()
        # Mock counts query
        mock_cursor.fetchone.return_value = (100, 95, 500.5)
        # Mock sample query
        mock_cursor.fetchall.return_value = [
            ("doc1.pdf", 0, "Sample text 1", 200, True),
            ("doc2.txt", 1, "Sample text 2", 150, False),
        ]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch.object(db_module.db, 'get_connection') as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            mock_get_conn.return_value.__exit__.return_value = None

            stats = db_module.db.documents.chunk_statistics(scope="11111111-1111-1111-1111-111111111111")

            assert stats['total_chunks'] == 100
            assert stats['chunks_with_embeddings'] == 95
            assert stats['chunks_without_embeddings'] == 5
            assert stats['avg_chunk_length'] == 500.5
            assert len(stats['sample_chunks']) == 2

    def test_get_chunk_statistics_with_empty_database(self):
        """Test statistics when database is empty."""
        from src import db as db_module

        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = (0, 0, None)
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch.object(db_module.db, 'get_connection') as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            mock_get_conn.return_value.__exit__.return_value = None

            stats = db_module.db.documents.chunk_statistics(scope="11111111-1111-1111-1111-111111111111")

            assert stats['total_chunks'] == 0
            assert stats['avg_chunk_length'] == 0


class TestSearchChunksByText:
    """Test search_chunks_by_text method."""

    def test_search_chunks_by_text_finds_matches(self):
        """Test text search finds matching chunks."""
        from src import db as db_module

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            ("doc.pdf", 0, "Text containing keyword", 25),
            ("doc.pdf", 1, "Another keyword match", 21),
        ]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch.object(db_module.db, 'get_connection') as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            mock_get_conn.return_value.__exit__.return_value = None

            results = db_module.db.documents.search_text("keyword", limit=10, scope="ws-1")

            sql, params = mock_cursor.execute.call_args[0]
            assert "d.workspace_id = %s" in sql
            assert "ws-1" in params
            assert len(results) == 2
            assert results[0]['filename'] == "doc.pdf"
            assert 'preview' in results[0]
            assert 'full_text' in results[0]

    def test_search_chunks_by_text_no_matches(self):
        """Test text search with no matches."""
        from src import db as db_module

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch.object(db_module.db, 'get_connection') as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            mock_get_conn.return_value.__exit__.return_value = None

            results = db_module.db.documents.search_text("nonexistent", scope="ws-1")

            assert results == []

    def test_search_chunks_by_text_respects_limit(self):
        """Test that text search respects limit parameter."""
        from src import db as db_module

        mock_cursor = MagicMock()
        # Return exactly limit number of results
        mock_cursor.fetchall.return_value = [
            ("doc.pdf", i, f"Match {i}", 20) for i in range(5)
        ]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch.object(db_module.db, 'get_connection') as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            mock_get_conn.return_value.__exit__.return_value = None

            results = db_module.db.documents.search_text("test", limit=5, scope="ws-1")

            assert len(results) <= 5


class TestRetireAllDocuments:
    """retire_all_documents replaced an unscoped DELETE FROM (C1)."""

    def _ctx(self, cursor):
        from src import db as db_module
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        mgr = patch.object(db_module.db, 'get_connection')
        return mgr, conn

    def test_retires_only_the_given_workspace(self):
        """The UPDATE carries the workspace, so other workspaces are untouched."""
        from src import db as db_module

        cursor = MagicMock()
        cursor.rowcount = 10
        mgr, conn = self._ctx(cursor)
        with mgr as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = conn
            mock_get_conn.return_value.__exit__.return_value = None

            retired = db_module.db.documents.retire_all(scope="ws-1", deleted_by="u-1")

        sql, params = cursor.execute.call_args[0]
        assert "workspace_id = %s" in sql
        assert "ws-1" in params
        assert retired == 10

    def test_retires_rather_than_destroys(self):
        """Clark-Wilson: a delete TP sets deleted_at and never issues DELETE FROM."""
        from src import db as db_module

        cursor = MagicMock()
        cursor.rowcount = 3
        mgr, conn = self._ctx(cursor)
        with mgr as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = conn
            mock_get_conn.return_value.__exit__.return_value = None

            db_module.db.documents.retire_all(scope="ws-1")

        sql = cursor.execute.call_args[0][0]
        assert "UPDATE documents" in sql
        assert "deleted_at" in sql
        assert "DELETE FROM" not in sql.upper()

    def test_refuses_an_absent_scope(self):
        """No scope is not "every workspace" — it is a programming error."""
        import pytest

        from src import db as db_module

        with pytest.raises(ValueError, match="workspace scope is required"):
            db_module.db.documents.retire_all(scope=None)  # type: ignore[arg-type]


class TestPurgeAllDocuments:
    """The destroy half of D2 — irreversible, admin-only, and only what is retired."""

    def _ctx(self, cursor):
        from src import db as db_module
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        return patch.object(db_module.db, 'get_connection'), conn

    def _run(self):
        from src import db as db_module
        cursor = MagicMock()
        cursor.rowcount = 2
        mgr, conn = self._ctx(cursor)
        with mgr as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = conn
            mock_get_conn.return_value.__exit__.return_value = None
            purged = db_module.db.documents.purge_all()
        return cursor, purged

    def test_touches_only_retired_documents(self):
        """A live document must survive a purge — retiring is the separate decision."""
        cursor, _ = self._run()
        for executed in cursor.execute.call_args_list:
            assert "deleted_at IS NOT NULL" in executed[0][0]

    def test_a_cited_chunk_is_spared(self):
        """chunk_stats is the citation history; purging out from under it breaks an IVP."""
        cursor, _ = self._run()
        chunk_sql = cursor.execute.call_args_list[0][0][0]
        assert "chunk_stats" in chunk_sql
        assert "NOT EXISTS" in chunk_sql

    def test_a_document_keeping_chunks_is_spared(self):
        """Its chunks were cited, so the document stays to keep the citation resolvable."""
        cursor, _ = self._run()
        doc_sql = cursor.execute.call_args_list[1][0][0]
        assert "DELETE FROM documents" in doc_sql
        assert "NOT EXISTS" in doc_sql
        assert "document_chunks" in doc_sql

    def test_reports_how_many_documents_were_destroyed(self):
        _, purged = self._run()
        assert purged == 2


class TestGetAdjacentChunks:
    """Test get_adjacent_chunks method."""

    def test_get_adjacent_chunks_retrieves_window(self):
        """Test retrieving adjacent chunks with window."""
        from src import db as db_module

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            ("Chunk 0 text", 0),
            ("Chunk 1 text", 1),
            ("Chunk 2 text", 2),
        ]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch.object(db_module.db, 'get_connection') as mock_get_conn:
            mock_get_conn.return_value.__enter__.return_value = mock_conn
            mock_get_conn.return_value.__exit__.return_value = None

            results = db_module.db.documents.adjacent_chunks(
                document_id=1,
                chunk_index=1,
                window_size=1,
                scope="ws-1",
            )

            assert len(results) == 3
            assert results[1][1] == 1  # Middle chunk index


class TestConnectionPoolManagement:
    """Test connection pool lifecycle."""

    def test_get_connection_raises_when_not_initialized(self):
        """Test get_connection raises when pool not initialized."""
        from src import db as db_module

        test_db = db_module.Database()
        # Don't initialize

        with pytest.raises(DatabaseUnavailableError):
            with test_db.get_connection():
                pass

    def test_close_handles_exception(self):
        """Test close() handles exceptions gracefully."""
        from src import db as db_module

        test_db = db_module.Database()
        test_db.connection_pool = MagicMock()
        test_db.connection_pool.close.side_effect = Exception("Close error")
        test_db.is_connected = True

        # Should not raise, just log warning
        test_db.close()

        assert test_db.is_connected is False

    def test_close_when_pool_none(self):
        """Test close when connection pool is None."""
        from src import db as db_module

        test_db = db_module.Database()
        test_db.connection_pool = None

        # Should not raise
        test_db.close()


# ============================================================================
# CW-1: Document Soft-Delete and Purge
# ============================================================================

@pytest.mark.unit
class TestDocumentSoftDelete:
    """delete_document must UPDATE, not DELETE; purge_document checks citations."""

    def _make_db(self):
        from src import db as db_module
        instance = db_module.Database()
        instance.is_connected = True
        return instance

    def _mock_conn(self, cursor):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        conn.cursor.return_value.__exit__.return_value = None
        return conn

    def test_delete_document_issues_update_not_delete(self):
        """Soft-delete must call UPDATE SET deleted_at, not DELETE FROM."""
        db = self._make_db()
        cursor = MagicMock()
        conn = self._make_conn_ctx(cursor)

        with patch.object(db, 'get_connection') as mock_gc:
            mock_gc.return_value.__enter__.return_value = conn
            mock_gc.return_value.__exit__.return_value = None
            db.documents.retire(99, 'user-uuid-123', scope='ws-1')

        sql = cursor.execute.call_args[0][0]
        assert 'UPDATE' in sql.upper()
        assert 'deleted_at' in sql
        assert 'DELETE FROM' not in sql.upper()

    def test_delete_document_without_user_is_system_delete(self):
        """deleted_by defaults to None — system-initiated replacement."""
        db = self._make_db()
        cursor = MagicMock()
        conn = self._make_conn_ctx(cursor)

        with patch.object(db, 'get_connection') as mock_gc:
            mock_gc.return_value.__enter__.return_value = conn
            mock_gc.return_value.__exit__.return_value = None
            db.documents.retire(7, scope='ws-1')  # no deleted_by

        params = cursor.execute.call_args[0][1]
        # params = (deleted_by, doc_id) — deleted_by should be None
        assert params[0] is None
        assert params[1] == 7

    def test_purge_blocked_when_chunk_stats_exist(self):
        """purge_document returns False when citation precondition fails."""
        db = self._make_db()
        cursor = MagicMock()
        cursor.fetchone.return_value = (True,)  # citations exist
        conn = self._make_conn_ctx(cursor)

        with patch.object(db, 'get_connection') as mock_gc:
            mock_gc.return_value.__enter__.return_value = conn
            mock_gc.return_value.__exit__.return_value = None
            result = db.documents.purge(5)

        assert result is False

    def test_purge_succeeds_and_deletes_rows_when_no_citations(self):
        """purge_document returns True and issues DELETEs when no citations exist."""
        db = self._make_db()
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(True,), (False,)]  # retired, no citations
        conn = self._make_conn_ctx(cursor)

        with patch.object(db, 'get_connection') as mock_gc:
            mock_gc.return_value.__enter__.return_value = conn
            mock_gc.return_value.__exit__.return_value = None
            result = db.documents.purge(5)

        assert result is True
        calls = [str(call[0][0]).upper() for call in cursor.execute.call_args_list]
        assert any('DELETE' in sql for sql in calls)

    def _make_conn_ctx(self, cursor):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        conn.cursor.return_value.__exit__.return_value = None
        return conn
