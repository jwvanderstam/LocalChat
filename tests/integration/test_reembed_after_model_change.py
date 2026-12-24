"""Vectors of two embedding models are never compared, and the old ones are made again.

Both models here make vectors of the same width, so without the recorded name the database
would compare them without an error. A run covers the whole installation, so these tests have a
database of their own.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from src import config
from src.rag.reembed import Reembedder

pytestmark = [pytest.mark.integration, pytest.mark.db]

X, Y = [1.0] + [0.0] * 767, [0.0, 1.0] + [0.0] * 766


class NewModel:
    """Embeds everything as X."""

    def get_embedding_model(self):
        return config.OLLAMA_EMBEDDING_MODEL

    def generate_embeddings_batch(self, model, texts):
        return [X for _ in texts]


@pytest.fixture(scope="module")
def database() -> Iterator[object]:
    from src.db import Database

    name = f"reembed_{uuid.uuid4().hex[:10]}"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config, "PG_DB", name)
        db = Database()
        ok, message = db.initialize()
        if not ok or not db.is_connected:
            pytest.skip(f"PostgreSQL is not available: {message}")
        yield db
        db.close()
    with psycopg.connect(
        host=config.PG_HOST, port=config.PG_PORT, user=config.PG_USER, password=config.PG_PASSWORD,
        dbname="postgres", autocommit=True,
    ) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def workspace(database, monkeypatch):
    """A workspace with a chunk and a memory of the old model, at the very vector a query has now."""
    workspace_id = database.workspaces.create(f"reembed-{uuid.uuid4().hex[:8]}", owner_id=None)
    monkeypatch.setattr(config, "OLLAMA_EMBEDDING_MODEL", "old-model:latest")
    doc_id = database.documents.insert("old.md", "text", workspace_id=workspace_id, scope=workspace_id)
    database.documents.insert_chunks([(doc_id, "zanzibar", 0, X)], scope=workspace_id)
    database.memories.insert("likes zanzibar", X, workspace_id=workspace_id)
    monkeypatch.setattr(config, "OLLAMA_EMBEDDING_MODEL", "new-model:latest")
    return workspace_id


def _found(database, workspace_id: str) -> tuple[int, int]:
    return (
        len(database.documents.search_similar(X, top_k=5, scope=workspace_id)),
        len(database.memories.search(X, scope=workspace_id)),
    )


def test_the_old_models_vectors_are_not_searched_until_they_are_made_again(database, workspace):
    assert _found(database, workspace) == (0, 0)
    [lexical] = database.documents.search_lexical("zanzibar", scope=workspace)
    assert database.documents.similarity_for_chunks(X, [lexical[5]], scope=workspace) == {}
    assert database.memories.is_duplicate(X, scope=workspace) is False

    assert Reembedder(database, NewModel()).run_once() is True

    assert _found(database, workspace) == (1, 1)
    assert database.documents.similarity_for_chunks(X, [lexical[5]], scope=workspace) == {lexical[5]: 1.0}
    assert database.memories.is_duplicate(X, scope=workspace) is True
    assert (database.documents.count_stale(), database.memories.count_stale()) == (0, 0)


def test_a_vector_from_before_the_column_counts_as_the_old_models(database, workspace):
    from src.utils.scope import ALL_WORKSPACES

    Reembedder(database, NewModel()).run_once()
    with database.get_connection(scope=ALL_WORKSPACES) as conn:
        conn.execute("UPDATE document_chunks SET embedding_model = NULL, embedding = NULL")
        conn.commit()

    assert database.documents.count_stale() >= 1
    assert _found(database, workspace)[0] == 0
    Reembedder(database, NewModel()).run_once()
    assert _found(database, workspace)[0] == 1


def test_a_contribution_keeps_the_name_of_the_model_that_made_its_vectors(database, workspace, monkeypatch):
    [document] = database.documents.list_all(scope=workspace)
    database.contributions.contribute(workspace, [document["id"]], contributed_by=None)

    def contributed() -> list[str]:
        rows = database.documents.search_similar(X, top_k=50, scope=workspace, global_tier=True)
        return [row[1] for row in rows]

    assert contributed() == []
    monkeypatch.setattr(config, "OLLAMA_EMBEDDING_MODEL", "old-model:latest")
    assert contributed() == ["old.md"]
