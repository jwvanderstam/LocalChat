"""CONN-1 — a removed connection can be made again, and picks up the documents that stayed.

Drives the real `SyncWorker` and `DocumentProcessor` against Postgres. The worker used to
hand ingest a randomly named temporary file, and ingest names the document after its file:
every change to a synced file added another document, and no delete event found one. With real
names, ingest's replace-by-filename must not reach a document that is not this file's.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.connectors.base import DocumentEvent, DocumentSource, EventType
from src.connectors.registry import ConnectorRegistry
from src.connectors.worker import SyncWorker
from tests.utils.fake_ollama import FakeOllama

pytestmark = [pytest.mark.integration, pytest.mark.db]

OLD = b"Quarterly maintenance covers the cooling units in hall B and the backup generators."
NEW = b"Yearly maintenance covers the access control readers at both entrances instead."
NAME = "plan.txt"


@pytest.fixture(scope="module")
def database():
    from src.db import Database

    db = Database()
    ok, message = db.initialize()
    if not ok or not db.is_connected:
        pytest.skip(f"PostgreSQL is not available: {message}")
    return db


@pytest.fixture(scope="module")
def processor(database) -> Iterator[object]:
    from src.ollama_client import OllamaClient
    from src.rag.processor import DocumentProcessor

    server = FakeOllama()
    base_url = server.start()
    try:
        yield DocumentProcessor(db=database, ollama_client=OllamaClient(base_url=base_url))
    finally:
        server.stop()


@pytest.fixture
def world(database, processor) -> Iterator[SimpleNamespace]:
    """A workspace, and a way to connect a source to it and sync one event through it."""
    tag = uuid.uuid4().hex[:8]
    leaver = database.users.create(f"leaver-{tag}", "x")
    owner = database.users.create(f"owner-{tag}", "x")
    workspace = database.workspaces.create(f"again-{tag}", owner_id=owner)
    database.members.add(workspace, leaver, "editor")
    registry = ConnectorRegistry()
    worker = SyncWorker(registry, database, processor)

    def connect(creator: str):
        config = {"secret": "s"}
        connector_id = database.connectors.create(
            "webhook", "Hook", config, workspace_id=workspace, created_by=creator
        )
        return registry.add(
            connector_id, "webhook", config, workspace_id=workspace, owner_user_id=creator
        )

    def sync(
        connector, kind: EventType, data: bytes = b"", name: str = NAME, item: str | None = None
    ) -> list[int]:
        """Sync one event; return the ids of the workspace's live documents."""
        event = DocumentEvent(kind, DocumentSource(source_id=item or name, filename=name))
        connector.poll = MagicMock(return_value=[event])
        connector.fetch = MagicMock(return_value=data)
        worker._sync_one(connector)
        return [d["id"] for d in database.documents.list_all(scope=workspace)]

    def reconnect():
        """The creator leaves, their connector is removed, and the owner connects again."""
        database.members.remove(workspace, leaver)
        assert worker._db.connectors.remove_abandoned() != []
        return connect(owner)

    yield SimpleNamespace(
        workspace=workspace, leaver=leaver, connect=connect, sync=sync, reconnect=reconnect
    )
    database.workspaces.retire(workspace)


def test_a_synced_document_carries_its_own_name(database, world):
    world.sync(world.connect(world.leaver), EventType.ADDED, OLD)
    assert [d["filename"] for d in database.documents.list_all(scope=world.workspace)] == [NAME]


def test_a_changed_file_updates_its_document(world):
    connector = world.connect(world.leaver)
    first = world.sync(connector, EventType.ADDED, OLD)
    assert (len(first), world.sync(connector, EventType.MODIFIED, NEW)) == (1, first)


@pytest.mark.parametrize("data", [OLD, NEW], ids=["unchanged", "changed since"])
def test_a_connection_made_again_does_not_import_a_document_twice(world, data):
    first = world.sync(world.connect(world.leaver), EventType.ADDED, OLD)
    assert (len(first), world.sync(world.reconnect(), EventType.ADDED, data)) == (1, first)


@pytest.mark.parametrize("data", [OLD, NEW], ids=["unchanged", "changed since"])
def test_a_connection_made_again_can_delete_what_the_first_one_brought_in(world, data):
    world.sync(world.connect(world.leaver), EventType.ADDED, OLD)
    again = world.reconnect()
    world.sync(again, EventType.ADDED, data)
    assert world.sync(again, EventType.DELETED) == []


def _contents(database, workspace: str) -> dict[int, str]:
    with database.get_connection(scope=workspace) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, content FROM documents WHERE workspace_id = %s AND deleted_at IS NULL",
            (workspace,),
        )
        return dict(cur.fetchall())


def test_a_synced_file_leaves_an_upload_of_the_same_name_alone(database, world):
    upload = database.documents.insert(
        NAME, "uploaded", workspace_id=world.workspace, scope=world.workspace
    )
    connector = world.connect(world.leaver)
    world.sync(connector, EventType.ADDED, OLD)
    beside = _contents(database, world.workspace)
    assert (len(beside), beside[upload]) == (2, "uploaded")
    assert world.sync(connector, EventType.DELETED) == [upload]


def test_an_upload_over_a_synced_document_belongs_to_the_person(
    database, processor, world, tmp_path
):
    connector = world.connect(world.leaver)
    (doc,) = world.sync(connector, EventType.ADDED, OLD)
    mine = b"The notes a person wrote about hall B, uploaded under the same name as the synced file."
    (tmp_path / NAME).write_bytes(mine)
    assert processor.ingest_document(str(tmp_path / NAME), workspace_id=world.workspace)[2] == doc
    world.sync(connector, EventType.MODIFIED, NEW)
    world.sync(connector, EventType.ADDED, OLD, item="b/plan.txt")
    beside = _contents(database, world.workspace)
    assert (len(beside), beside[doc]) == (3, mine.decode())
    world.sync(connector, EventType.DELETED, item="b/plan.txt")
    assert world.sync(connector, EventType.DELETED) == [doc]


@pytest.mark.parametrize("data", [OLD, NEW], ids=["renamed only", "changed too"])
def test_a_file_renamed_at_the_source_renames_its_document(database, world, data):
    connector = world.connect(world.leaver)
    first = world.sync(connector, EventType.ADDED, OLD, item="id-1")
    renamed = world.sync(connector, EventType.MODIFIED, data, name="Final plan.md", item="id-1")
    names = [d["filename"] for d in database.documents.list_all(scope=world.workspace)]
    assert (renamed, names) == (first, ["Final plan.md"])
    assert _contents(database, world.workspace) == {first[0]: data.decode()}


def test_an_event_without_a_file_name_leaves_the_document_as_it_was(database, world):
    connector = world.connect(world.leaver)
    world.sync(connector, EventType.ADDED, OLD, item="id-1")
    world.sync(connector, EventType.MODIFIED, NEW, name="folder/", item="id-1")
    documents = database.documents.list_all(scope=world.workspace)
    assert [d["filename"] for d in documents] == [NAME]
    assert list(_contents(database, world.workspace).values()) == [OLD.decode()]


def test_a_file_renamed_to_a_taken_name_does_not_replace_its_holder(database, world):
    upload = database.documents.insert(
        "taken.txt", "uploaded", workspace_id=world.workspace, scope=world.workspace
    )
    connector = world.connect(world.leaver)
    doc = max(world.sync(connector, EventType.ADDED, OLD, item="id-1"))
    for _ in range(2):
        world.sync(connector, EventType.MODIFIED, NEW, name="taken.txt", item="id-1")
    assert _contents(database, world.workspace) == {upload: "uploaded", doc: NEW.decode()}


def test_two_connectors_with_the_same_file_name_keep_their_own_documents(database, world):
    first, second = world.connect(world.leaver), world.connect(world.leaver)
    (doc,) = world.sync(first, EventType.ADDED, OLD)
    world.sync(second, EventType.ADDED, NEW)
    beside = _contents(database, world.workspace)
    assert (len(beside), beside[doc]) == (2, OLD.decode())
    assert world.sync(second, EventType.DELETED) == [doc]


def test_files_of_one_name_in_two_folders_stay_two_documents(database, world):
    connector = world.connect(world.leaver)
    world.sync(connector, EventType.ADDED, OLD, item="a/plan.txt")
    world.sync(connector, EventType.ADDED, NEW, item="b/plan.txt")
    assert sorted(_contents(database, world.workspace).values()) == sorted([OLD.decode(), NEW.decode()])
    world.sync(connector, EventType.DELETED, item="a/plan.txt")
    assert list(_contents(database, world.workspace).values()) == [NEW.decode()]


def test_a_connection_made_again_recognises_both_files_of_one_name(world):
    connector = world.connect(world.leaver)
    world.sync(connector, EventType.ADDED, OLD, item="a/plan.txt")
    both = world.sync(connector, EventType.ADDED, NEW, item="b/plan.txt")
    again = world.reconnect()
    world.sync(again, EventType.ADDED, NEW, item="b/plan.txt")
    assert (len(both), sorted(world.sync(again, EventType.ADDED, OLD, item="a/plan.txt"))) == (
        2, sorted(both))


def test_a_name_with_a_path_in_it_stays_inside_the_temporary_folder(database, world, tmp_path):
    outside = tmp_path / NAME
    world.sync(world.connect(world.leaver), EventType.ADDED, OLD, name=str(outside))
    stored = [d["filename"] for d in database.documents.list_all(scope=world.workspace)]
    assert (outside.exists(), stored) == (False, [NAME])


def test_a_connector_cannot_write_over_an_upload(database, world):
    """What the ingest meets when an upload arrived after it looked the document up."""
    upload = database.documents.insert(
        NAME, "uploaded", workspace_id=world.workspace, scope=world.workspace
    )
    written = database.documents.update(upload, "synced", source_id="c-1", scope=world.workspace)
    assert written is False
    assert database.documents.update(upload, "newer upload", source_id=None, scope=world.workspace) is True
