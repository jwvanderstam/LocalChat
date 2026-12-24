"""TQ-5b: the migration chain builds the whole schema, and running it twice changes nothing.

On a database of its own, so nothing depends on what an earlier test left behind:

* `alembic upgrade head` succeeds on an **empty** database, judged by exit status.
* the database lands on the single head the script directory declares.
* a second upgrade is a no-op.
* `Database.initialize()`, the application's boot, runs the same chain, raises when it
  fails, and accepts a database newer than the code.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.db]

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _admin_dsn() -> dict[str, object]:
    from src import config

    return {
        "host": config.PG_HOST,
        "port": config.PG_PORT,
        "user": config.PG_USER,
        "password": config.PG_PASSWORD,
        "dbname": "postgres",
        "connect_timeout": 5,
    }


def _alembic(command: str, dbname: str) -> subprocess.CompletedProcess[str]:
    """Run alembic as a process, so the assertion can be its exit status."""
    env = {**os.environ, "PG_DB": dbname}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *command.split()],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=300,
    )


@contextmanager
def _database_at(revision: str) -> Iterator[str]:
    """An empty database of its own, taken to *revision* by Alembic alone."""
    dbname = f"tq5b_{uuid.uuid4().hex[:10]}"
    try:
        with psycopg.connect(**_admin_dsn(), autocommit=True) as conn:  # type: ignore[arg-type]
            conn.execute(f'CREATE DATABASE "{dbname}"')
    except psycopg.Error as exc:
        pytest.skip(f"PostgreSQL is not available: {exc}")
    try:
        result = _alembic(f"upgrade {revision}", dbname)
        assert result.returncode == 0, result.stderr
        yield dbname
    finally:
        with psycopg.connect(**_admin_dsn(), autocommit=True) as conn:  # type: ignore[arg-type]
            conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')


@pytest.fixture(scope="module")
def migrated_database() -> Iterator[str]:
    with _database_at("head") as dbname:
        yield dbname


@pytest.mark.db
class TestTheChainApplies:
    def test_an_empty_database_lands_on_the_declared_head(self, migrated_database):
        current = _alembic("current", migrated_database).stdout.strip().splitlines()
        heads = _alembic("heads", migrated_database).stdout.strip().splitlines()
        assert current
        assert heads
        assert current[-1].split()[0] == heads[-1].split()[0]

    def test_the_head_is_marked_as_such(self, migrated_database):
        """`current` naming a revision that is not head means the chain stopped early."""
        current = _alembic("current", migrated_database).stdout.strip()
        assert "(head)" in current, current


@pytest.mark.db
class TestRunningItAgainChangesNothing:
    """Idempotency is what "additive migrations only" claims; nothing checked it."""

    def test_second_upgrade_exits_zero(self, migrated_database):
        _alembic("upgrade head", migrated_database)
        assert _alembic("upgrade head", migrated_database).returncode == 0

    def test_second_upgrade_leaves_the_revision_alone(self, migrated_database):
        _alembic("upgrade head", migrated_database)
        before = _alembic("current", migrated_database).stdout.strip()
        _alembic("upgrade head", migrated_database)
        assert _alembic("current", migrated_database).stdout.strip() == before

    def test_second_upgrade_applies_no_revision(self, migrated_database):
        """The stronger form: not just the same end state, but no work done."""
        _alembic("upgrade head", migrated_database)
        again = _alembic("upgrade head", migrated_database)
        assert "Running upgrade" not in (again.stdout + again.stderr)


@pytest.mark.db
class TestTheUnusedTablesAreDropped:
    """0026 is the one migration that destroys, so what it takes is spelled out."""

    @staticmethod
    def _tables(dbname: str) -> set[str]:
        with psycopg.connect(**{**_admin_dsn(), "dbname": dbname}) as conn:  # type: ignore[arg-type]
            rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
        return {row[0] for row in rows}

    def test_exactly_three_tables_go_even_when_they_hold_rows(self):
        """Never migrated past 0025, so a table dropped too many is still there to miss."""
        with _database_at("0025") as dbname:
            before = self._tables(dbname)
            with psycopg.connect(**{**_admin_dsn(), "dbname": dbname}) as conn:  # type: ignore[arg-type]
                conn.execute("INSERT INTO oauth_tokens (provider, access_token) VALUES ('google', 'x')")
            assert _alembic("upgrade 0026", dbname).returncode == 0
            assert before - self._tables(dbname) == {"oauth_tokens", "entities", "entity_relations"}


@pytest.mark.db
class TestTheCheckWouldNoticeAFailure:
    """Guards the assertions above. A runner that reports success regardless proves
    nothing, and this suite's whole value is that it fails when the chain does."""

    def test_a_bad_revision_target_is_a_non_zero_exit(self, migrated_database):
        result = _alembic("upgrade nonexistent_revision", migrated_database)
        assert result.returncode != 0


@pytest.mark.db
class TestTheBootStopsUnlessTheSchemaIsUsable:
    """`Database.initialize()` in a process of its own, against a real database."""

    @staticmethod
    def _initialize(dbname: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c",
             "from src.db import Database; raise SystemExit(0 if Database().initialize()[0] else 3)"],
            cwd=REPO_ROOT, env={**os.environ, "PG_DB": dbname},
            capture_output=True, text=True, timeout=300,
        )

    @staticmethod
    def _stamp(dbname: str, revision: str) -> None:
        with psycopg.connect(**{**_admin_dsn(), "dbname": dbname}) as conn:  # type: ignore[arg-type]
            conn.execute("UPDATE alembic_version SET version_num = %s", (revision,))

    def test_a_failing_migration_raises(self, migrated_database):
        """0017 onwards alters `documents`; without that table the chain cannot apply."""
        head = _alembic("current", migrated_database).stdout.split()[0]
        dsn = {**_admin_dsn(), "dbname": migrated_database}
        self._stamp(migrated_database, "0016")
        with psycopg.connect(**dsn) as conn:  # type: ignore[arg-type]
            conn.execute("ALTER TABLE documents RENAME TO documents_away")
        try:
            result = self._initialize(migrated_database)
        finally:
            with psycopg.connect(**dsn) as conn:  # type: ignore[arg-type]
                conn.execute("ALTER TABLE documents_away RENAME TO documents")
            self._stamp(migrated_database, head)
        assert result.returncode == 1, "a refused schema must raise, not report an unavailable database"
        assert 'relation "documents" does not exist' in result.stderr

    def test_a_schema_newer_than_the_code_is_accepted(self, migrated_database):
        """Rolling the image back is supported; refusing to start would remove it."""
        head = _alembic("current", migrated_database).stdout.split()[0]
        self._stamp(migrated_database, "9999")
        try:
            result = self._initialize(migrated_database)
        finally:
            self._stamp(migrated_database, head)
        assert result.returncode == 0, result.stderr
        assert "newer than this version" in result.stdout + result.stderr
