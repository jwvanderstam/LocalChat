"""CONN-1 — a connector stops syncing once the user who created it has lost access.

A connector spends its creator's OAuth token and publishes into their workspace, so losing
the membership or the account ends it: the next sync ingests nothing and the connector is
retired, while the documents it already brought in stay. Decided in October 2026, and
enforced by nothing until now. Drives the real `SyncWorker` and registry against Postgres.
"""

from __future__ import annotations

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

    from src.app_bootstrap import _run_alembic_migrations

    _run_alembic_migrations()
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


@pytest.mark.parametrize("lose_access", [_leave_the_workspace, _retire_the_user, _deactivate_the_user])
def test_a_sync_after_the_creator_lost_access_ingests_nothing_and_retires_the_connector(
    database, connect, lose_access
):
    c = connect()
    assert (c.sync(), c.is_live()) == (1, True)
    lose_access(database, c)
    assert (c.sync(), c.is_live(), c.registry.get(c.id)) == (0, False, None)


def test_the_sync_log_says_why_the_connector_stopped(database, connect):
    c = connect()
    _leave_the_workspace(database, c)
    c.sync()
    assert database.connectors.sync_history(c.id)[0]["error"] == (
        "Stopped: the user who created this connector no longer has access"
    )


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


def test_a_connector_with_no_recorded_creator_keeps_syncing(connect):
    # Older than migration 0016: nobody is recorded, so nobody can have left.
    c = connect(has_creator=False)
    assert (c.sync(), c.is_live()) == (1, True)
