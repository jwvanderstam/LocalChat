"""The pool checks a connection before handing it out.

The behaviour this configuration buys, a killed connection being replaced before the
caller sees it, is proven against a real PostgreSQL in
`tests/integration/test_pool_survives_a_lost_database.py`. This file only asserts that the
pool is asked to do it, also when the database had to be created first.
"""

from unittest.mock import MagicMock, patch

import psycopg
import pytest
from psycopg_pool import ConnectionPool

pytestmark = pytest.mark.unit


def _database():
    from src import db as db_module

    return db_module.Database()


def _initialise(pool_patch):
    test_db = _database()
    mock_conn = MagicMock()
    mock_conn.info.transaction_status = 0

    with patch.object(test_db, "check_server_availability", return_value=(True, "OK")):
        with patch("psycopg.connect", return_value=mock_conn):
            with patch("src.db.connection.ConnectionPool", pool_patch):
                with patch("src.db.schema.migrate"):
                    test_db.initialize()
    return test_db


class TestTheNormalPath:
    def test_the_pool_is_told_to_check_connections(self):
        """Asserted against the pool class's own attribute, so a hand-rolled
        no-op passed as `check` would fail this rather than satisfy it."""
        pool = MagicMock()
        _initialise(pool)

        assert pool.call_args.kwargs["check"] is pool.check_connection


class TestTheDatabaseDidNotExistPath:
    def test_the_database_is_created_and_its_pool_checks_connections_too(self):
        missing = psycopg.OperationalError('FATAL:  database "rag_db" does not exist')
        pool, connections = MagicMock(), MagicMock(side_effect=[missing, MagicMock(), MagicMock()])
        test_db = _database()

        with patch.object(test_db, "check_server_availability", return_value=(True, "OK")), \
             patch("psycopg.connect", connections), \
             patch("src.db.connection.ConnectionPool", pool), \
             patch("src.db.schema.migrate"):
            ok, _ = test_db.initialize()

        assert ok is True
        assert [c.kwargs["dbname"] for c in connections.call_args_list] == ["rag_db", "postgres", "rag_db"]
        assert pool.call_args.kwargs["check"] is pool.check_connection


class TestTheDependencyStillOffersIt:
    def test_psycopg_pool_provides_check_connection(self):
        """The reference above is only as good as psycopg keeping this callable.

        An upgrade that renamed or removed it would leave the mocked tests green
        and the real pool constructed with `check=<AttributeError>`.
        """
        assert callable(ConnectionPool.check_connection)
