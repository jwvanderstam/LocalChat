"""What a caller who may act is told when the thing itself is missing, or cannot be done.

Driven on the real application and the real services over a database that holds nothing, so
the status and the message are the ones a client gets.
"""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.app_fastapi import create_app
from tests.utils.auth import WORKSPACE_ID, admin_headers, authorise_db

ABSENT = "99999999-9999-9999-9999-999999999999"
CONVERSATION = f"/api/conversations/{ABSENT}"
MEMBER = f"/api/workspaces/{WORKSPACE_ID}/members/{ABSENT}"


@pytest.fixture
def db() -> MagicMock:
    db = authorise_db(MagicMock(), role="admin", member_role="owner")
    db.documents.chunk_by_id.return_value = None
    db.documents.retire.return_value = False
    db.conversations.messages.return_value = None
    db.conversations.document_filter.return_value = None
    db.conversations.set_document_filter.return_value = False
    db.users.get_by_id.return_value = None
    db.users.update.return_value = False
    db.members.remove.return_value = False
    db.api_keys.revoke.return_value = False
    db.feedback.reranker_versions.return_value = []
    return db


@pytest.fixture
def client(db) -> TestClient:
    app = create_app({"TESTING": True})
    app.state.db = db
    app.state.startup_status = {"database": False}
    client = TestClient(app)
    client.headers.update(admin_headers())
    return client


@pytest.mark.parametrize(
    ("method", "path", "body", "status", "message"),
    [
        ("POST", "/api/annotations", {"chunk_id": 1, "text": "note"}, 404, "Chunk or conversation not found"),
        ("GET", f"/api/users/{ABSENT}", None, 404, "User not found"),
        ("PUT", f"/api/users/{ABSENT}", {"email": "a@example.com"}, 404, "User not found"),
        ("DELETE", "/api/documents/1", None, 404, "Document not found"),
        ("GET", f"{CONVERSATION}/export?format=txt", None, 400, "Invalid format. Use json, markdown, pdf, or docx."),
        ("GET", f"{CONVERSATION}/export", None, 404, "Conversation not found"),
        ("GET", f"{CONVERSATION}/documents", None, 404, "Conversation not found"),
        ("PUT", f"{CONVERSATION}/documents", {"filenames": []}, 404, "Conversation not found"),
        ("POST", "/api/reranker/train", None, 503, "Database unavailable"),
        ("POST", f"/api/reranker/promote/{ABSENT}", None, 404, "Version not found"),
        ("POST", f"/api/reranker/rollback/{ABSENT}", None, 404, "Version not found"),
        ("DELETE", MEMBER, None, 404, "Member not found"),
        ("DELETE", f"/api/workspaces/{WORKSPACE_ID}/keys/{ABSENT}", None, 404, "Key not found"),
    ],
)
def test_the_refusal_names_what_is_missing(client, method, path, body, status, message):
    answer = client.request(method, path, json=body)
    assert (answer.status_code, answer.json()) == (status, {"success": False, "message": message})


def test_an_export_whose_library_is_missing_is_a_501(client, db, monkeypatch):
    db.conversations.messages.return_value = []
    monkeypatch.setattr("src.utils.export.export_conversation_pdf", MagicMock(side_effect=ImportError))
    answer = client.get(f"{CONVERSATION}/export?format=pdf")
    assert (answer.status_code, answer.json()["message"]) == (501, "Export format not available")


def test_a_file_over_the_limit_is_a_413_that_names_the_limit(client, monkeypatch):
    monkeypatch.setattr("src.config.MAX_CONTENT_LENGTH", 1024 * 1024)
    answer = client.post("/api/documents/upload", files={"files": ("big.txt", b"x" * (1024 * 1024 + 1))})
    assert (answer.status_code, answer.json()["message"]) == (413, "File too large. The limit is 1 MB.")
