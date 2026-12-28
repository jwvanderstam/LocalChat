"""CONN-1 — a connector is removed once the user who created it has lost access.

A connector publishes into its creator's workspace, so losing the right to publish there (the
membership, the account, or a role above viewer) ends it: the next sync ingests nothing and deletes the connector and its sync log. The
documents it already brought in stay. Deactivating the account can be undone, so that only
pauses the connector. Drives the real `SyncWorker` and registry against Postgres.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.connectors.base import DocumentEvent, DocumentSource, EventType
from src.connectors.registry import ConnectorRegistry
from src.connectors.worker import SyncWorker
from src.utils.scope import ALL_WORKSPACES

pytestmark = [pytest.mark.integration, pytest.mark.db]


@pytest.fixture(scope="module")
def database():
    from src.db import Database

    db = Database()
    ok, message = db.initialize()
    if not ok or not db.is_connected:
        pytest.skip(f"PostgreSQL is not available: {message}")
    return db


@pytest.fixture
def connect(database) -> Callable[..., SimpleNamespace]:
    """Build a webhook connector, one event waiting, whose creator is a member or an admin."""

    def _connect(role: str = "user", member: bool = True, has_creator: bool = True) -> SimpleNamespace:
        tag = uuid.uuid4().hex[:8]
        creator = database.users.create(f"creator-{tag}", "x", role=role)
        workspace = database.workspaces.create(f"conn1-{tag}", owner_id=None)
        if member:
            database.members.add(workspace, creator, "editor")
        config = {"secret": "s"}
        created_by = creator if has_creator else None
        connector_id = database.connectors.create(
            "webhook", "Hook", config, workspace_id=workspace, created_by=created_by
        )
        registry = ConnectorRegistry()
        connector = registry.add(
            connector_id, "webhook", config, workspace_id=workspace, owner_user_id=created_by
        )
        event = DocumentEvent(EventType.ADDED, DocumentSource(source_id="a.txt", filename="a.txt"))
        connector.poll = MagicMock(return_value=[event])
        connector.fetch = MagicMock(return_value=b"text")
        processor = MagicMock()
        processor.ingest_document.return_value = (True, "ok", 1)
        worker = SyncWorker(registry, database, processor)

        def sync() -> int:
            """Run one sync and return how many documents it ingested."""
            processor.ingest_document.reset_mock()
            worker._sync_one(connector)
            return processor.ingest_document.call_count

        return SimpleNamespace(
            creator=creator, workspace=workspace, id=connector_id, registry=registry, sync=sync,
            is_live=lambda: database.connectors.get(connector_id, scope=ALL_WORKSPACES) is not None,
        )

    return _connect


def _leave_the_workspace(database, c) -> None:
    database.members.remove(c.workspace, c.creator)


def _retire_the_user(database, c) -> None:
    database.users.retire(c.creator)


def _deactivate_the_user(database, c) -> None:
    database.users.update(c.creator, is_active=False)


@pytest.mark.parametrize("lose_access", [_leave_the_workspace, _retire_the_user])
def test_a_sync_after_the_creator_lost_access_ingests_nothing_and_removes_the_connector(
    database, connect, lose_access
):
    c = connect()
    assert (c.sync(), c.is_live()) == (1, True)
    lose_access(database, c)
    assert (c.sync(), c.is_live(), c.registry.get(c.id)) == (0, False, None)


def test_nothing_of_the_connector_is_left_behind(database, connect):
    c = connect()
    c.sync()
    assert len(database.connectors.sync_history(c.id)) == 1
    _leave_the_workspace(database, c)
    c.sync()
    with database.get_connection(scope=ALL_WORKSPACES) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM connectors WHERE id = %s", (c.id,))
        assert (cur.fetchone()[0], database.connectors.sync_history(c.id)) == (0, [])


@pytest.mark.parametrize(
    ("role", "member"), [("user", True), ("admin", False)], ids=["member", "admin"]
)
def test_a_deactivated_creator_pauses_the_connector_until_reactivated(
    database, connect, role, member
):
    c = connect(role=role, member=member)
    _deactivate_the_user(database, c)
    assert (c.sync(), c.is_live(), c.registry.get(c.id) is not None) == (0, True, True)
    database.users.update(c.creator, is_active=True)
    assert c.sync() == 1


def test_a_creator_who_may_now_only_read_loses_the_connector(database, connect):
    c = connect()
    database.members.add(c.workspace, c.creator, "viewer")
    assert (c.sync(), c.is_live()) == (0, False)


def test_leaving_the_workspace_while_deactivated_removes_the_connector(database, connect):
    c = connect()
    _deactivate_the_user(database, c)
    _leave_the_workspace(database, c)
    assert (c.sync(), c.is_live()) == (0, False)


def test_access_given_back_while_the_delete_waits_saves_the_connector(database, connect):
    c = connect()
    _leave_the_workspace(database, c)
    with database.get_connection(scope=ALL_WORKSPACES) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM connectors WHERE id = %s FOR UPDATE", (c.id,))
        waiting = threading.Thread(target=database.connectors.remove_abandoned)
        waiting.start()
        deadline = time.monotonic() + 10
        blocked = 0
        while not blocked and time.monotonic() < deadline:
            with database.get_connection() as other, other.cursor() as probe:
                probe.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
                    " AND datname = current_database()"
                )
                blocked = probe.fetchone()[0]
        database.members.add(c.workspace, c.creator, "editor")
        conn.commit()
    waiting.join(timeout=10)
    assert (blocked, c.is_live()) == (1, True)


def test_a_retired_workspace_pauses_its_connector_and_keeps_it(database, connect):
    c = connect()
    database.workspaces.retire(c.workspace)
    assert (c.sync(), c.is_live()) == (0, True)


def test_a_connector_removed_behind_the_registrys_back_is_skipped(database, connect):
    c = connect()
    _leave_the_workspace(database, c)
    database.connectors.remove_abandoned()
    assert (c.registry.get(c.id) is not None, c.sync()) == (True, 0)


def test_a_disabled_connector_is_removed_by_the_next_sync_of_any_other(database, connect):
    gone, running = connect(), connect()
    database.connectors.update(gone.id, scope=gone.workspace, enabled=False)
    _leave_the_workspace(database, gone)
    assert (running.sync(), gone.is_live()) == (1, False)


def test_documents_already_ingested_stay(database, connect):
    c = connect()
    doc = database.documents.insert(
        "a.txt", "text", workspace_id=c.workspace, source_id=c.id, scope=c.workspace
    )
    _leave_the_workspace(database, c)
    c.sync()
    assert [d["id"] for d in database.documents.list_all(scope=c.workspace)] == [doc]


def test_membership_of_another_workspace_does_not_keep_the_connector(database, connect):
    c = connect()
    other = database.workspaces.create(f"other-{uuid.uuid4().hex[:8]}", owner_id=c.creator)
    assert database.members.role(other, c.creator) == "owner"
    _leave_the_workspace(database, c)
    assert (c.sync(), c.is_live()) == (0, False)


def test_a_global_admin_needs_no_membership(connect):
    # An admin may create a connector in any workspace without joining it.
    c = connect(role="admin", member=False)
    assert (c.sync(), c.is_live()) == (1, True)


def test_a_retired_admins_connector_stops(database, connect):
    c = connect(role="admin", member=False)
    _retire_the_user(database, c)
    assert (c.sync(), c.is_live()) == (0, False)


def test_a_connector_with_no_recorded_creator_is_removed(connect):
    # Older than migration 0016: nobody is recorded whose right to publish could be checked.
    c = connect(has_creator=False)
    assert (c.sync(), c.is_live()) == (0, False)
