"""A rejected field is answered with a 400 that names it, never with a 500.

Found while wiring an n8n bridge to `/api/chat`: an empty `conversation_id` was answered
with a 500, which pointed the caller at the server when the fix was in their request. The
empty id itself is read as "no conversation yet", which is what a client that always sends
the field means.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.models import ChatRequest
from src.routes_fastapi.api_routes import router
from tests.utils.app import route_app
from tests.utils.auth import auth_headers, authenticated_state

VALID_ID = str(uuid.uuid4())


@pytest.fixture
def client():
    app = route_app()
    app.include_router(router, prefix="/api")
    app.state = authenticated_state()
    client = TestClient(app, raise_server_exceptions=False)
    client.headers.update(auth_headers())
    return client


@pytest.mark.unit
@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"message": "hoi", "conversation_id": "null"}, "conversation_id: must be a valid UUID"),
        ({"message": "   "}, "message is required"),
        ({}, "message is required"),
        ([], "The request body must be a JSON object"),
    ],
)
def test_a_refused_body_is_a_400_that_names_the_field(client, body, message):
    resp = client.post("/api/chat", json=body)
    assert (resp.status_code, resp.json()) == (400, {"success": False, "message": message})


@pytest.mark.unit
class TestEmptyConversationIdMeansNewConversation:
    def test_empty_string_is_read_as_absent(self):
        assert ChatRequest(message="hoi", conversation_id="").conversation_id is None

    def test_whitespace_is_read_as_absent(self):
        assert ChatRequest(message="hoi", conversation_id="   ").conversation_id is None

    def test_an_omitted_id_is_still_none(self):
        assert ChatRequest(message="hoi").conversation_id is None


@pytest.mark.unit
class TestARealIdIsStillRequiredToBeReal:
    """The negative space: "empty means new" must not become "anything means new"."""

    def test_a_valid_uuid_is_kept_unchanged(self):
        assert ChatRequest(message="hoi", conversation_id=VALID_ID).conversation_id == VALID_ID

    def test_the_literal_string_null_is_still_rejected(self):
        """A client sending "null" has a bug; silently starting a new conversation
        would lose the thread every turn and look like the model forgetting."""
        with pytest.raises(ValidationError):
            ChatRequest(message="hoi", conversation_id="null")

    def test_a_malformed_uuid_is_still_rejected(self):
        with pytest.raises(ValidationError):
            ChatRequest(message="hoi", conversation_id="not-a-uuid")
