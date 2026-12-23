"""Which chunks survive the lexical search's LIMIT must not depend on where their rows are stored.

Dozens of chunks commonly tie on the lexical score. Without a tie-break, adding or editing any
document could change which of them reached the reranker.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.db]


@pytest.fixture(scope="module")
def database():
    from src.db import Database

    db = Database()
    ok, message = db.initialize()
    if not ok or not db.is_connected:
        pytest.skip(f"PostgreSQL is not available: {message}")
    return db


def test_tied_chunks_keep_their_order_when_their_rows_move(database):
    workspace = database.workspaces.create(f"ties-{uuid.uuid4().hex[:8]}", owner_id=None)
    doc_id = database.documents.insert("ties.md", "text", workspace_id=workspace, scope=workspace)
    embedding = [1.0] + [0.0] * 767
    database.documents.insert_chunks(
        [(doc_id, f"zanzibar passage{n}", n, embedding) for n in range(30)], scope=workspace
    )

    def survivors() -> list[int]:
        rows = database.documents.search_lexical("zanzibar", top_k=3, scope=workspace)
        assert len({row[3] for row in rows}) == 1  # they do tie
        return [row[2] for row in rows]

    try:
        assert survivors() == [0, 1, 2]
        # An update writes a new row version elsewhere, which is what changes the storage order.
        with database.get_connection(scope=workspace) as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE document_chunks SET metadata = '{}' WHERE document_id = %s AND chunk_index < 15", (doc_id,)
            )
            conn.commit()
        assert survivors() == [0, 1, 2]
    finally:
        database.workspaces.retire(workspace)
