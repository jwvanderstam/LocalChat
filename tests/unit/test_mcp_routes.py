"""`POST /mcp` — who is admitted, and what a tool call answers.

The protocol is driven raw here, one JSON-RPC message per request, so a refusal is seen as
the status a client sees. `tests/integration/test_mcp_endpoint.py` drives it with a real client.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import MagicMock

import anyio
import pytest
from fastapi.testclient import TestClient
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src import config
from src.routes_fastapi import mcp_routes
from src.security_fastapi import limiter
from src.services.errors import ServiceError
from tests.utils.app import route_app
from tests.utils.auth import WORKSPACE_ID, auth_headers, authenticated_state

pytestmark = pytest.mark.unit

KEY = {"Authorization": "Bearer lcw_a-valid-key"}
OTHER_WORKSPACE = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def search(monkeypatch) -> MagicMock:
    service = MagicMock()
    service.passages.return_value = "the passages"
    monkeypatch.setattr(mcp_routes, "search_service", lambda _request: service)
    return service


@pytest.fixture
def client(search) -> TestClient:
    app = route_app()
    app.include_router(mcp_routes.router)
    app.state = authenticated_state()
    app.state.db.api_keys.resolve.side_effect = (
        lambda key: (WORKSPACE_ID, "viewer") if key == "lcw_a-valid-key" else None
    )
    return TestClient(app)


def _post(client: TestClient, method: str, params: dict[str, Any] | None = None, **headers: str):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"Accept": "application/json, text/event-stream", **headers},
    )


def _search(client: TestClient, arguments: dict[str, Any], name: str = "search_documents", **headers: str):
    return _post(client, "tools/call", {"name": name, "arguments": arguments}, **{**KEY, **headers})


class TestWhoIsAdmitted:
    def test_a_workspace_key_searches_its_own_workspace(self, client, search):
        response = _search(client, {"query": "holidays"})

        assert response.status_code == 200
        assert response.json()["result"]["content"] == [{"type": "text", "text": "the passages"}]
        search.passages.assert_called_once_with("holidays", WORKSPACE_ID)

    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer lcw_revoked"}])
    def test_no_key_or_a_dead_one_is_a_401_naming_the_scheme(self, client, search, headers):
        response = _post(client, "tools/list", **headers)

        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"

    def test_a_key_cannot_name_another_workspace(self, client, search):
        response = _search(client, {"query": "q"}, **{"X-Workspace-ID": OTHER_WORKSPACE})

        assert response.status_code == 403
        search.passages.assert_not_called()

    @pytest.mark.parametrize("role", ["user", "admin"])
    def test_a_user_session_is_refused(self, client, search, role):
        """An administrator's session that names no workspace would search all of them."""
        client.app.state.db.users.get_role.return_value = role
        client.app.state.db.members.for_user.return_value = [{"id": WORKSPACE_ID}]

        response = _post(client, "tools/list", **auth_headers(role=role))

        assert response.status_code == 403
        assert response.json()["message"] == "Use a workspace API key"

    def test_a_browser_request_is_refused_even_with_a_key(self, client, search):
        response = _search(client, {"query": "q"}, Origin="http://localhost:5000")

        assert response.status_code == 403
        search.passages.assert_not_called()

    @pytest.mark.parametrize("method", ["GET", "DELETE"])
    def test_there_is_no_session_to_open_or_close(self, client, method):
        assert client.request(method, "/mcp", headers=KEY).status_code == 405


class TestOneKeyCannotStarveTheApplication:
    def test_requests_are_rate_limited(self, client, monkeypatch):
        monkeypatch.setattr(limiter, "enabled", True)
        limiter.reset()
        client.app.state.limiter = limiter
        client.app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
        allowed = int(config.RATELIMIT_GENERAL.split()[0])

        statuses = [_post(client, "tools/list", **KEY).status_code for _ in range(allowed + 1)]
        limiter.reset()

        assert statuses == [200] * allowed + [429]

    def test_searches_beyond_their_slots_are_told_to_wait_and_take_no_thread(
        self, client, search, monkeypatch
    ):
        monkeypatch.setattr(mcp_routes, "_slots", anyio.CapacityLimiter(1))
        started, answer = threading.Event(), threading.Event()

        def hang(_query: str, _scope: str) -> str:
            started.set()
            answer.wait(10)
            return "late"

        search.passages.side_effect = hang
        with client, ThreadPoolExecutor(1) as other:
            first = other.submit(_search, client, {"query": "first"})
            assert started.wait(10)
            # Only for the search that must be refused. A pause of the interpreter longer than the
            # wait refuses a search although a slot is free, and that once hit the first one.
            with monkeypatch.context() as impatient:
                impatient.setattr(mcp_routes, "_SLOT_WAIT_SECONDS", 0.05)
                second = _search(client, {"query": "second"}).json()["result"]
            answer.set()
            assert first.result(10).json()["result"]["content"][0]["text"] == "late"
            third = _search(client, {"query": "third"}).json()["result"]

        assert second["isError"] is True
        assert second["content"][0]["text"] == "Search is busy: try again in a moment"
        assert third["isError"] is False
        assert [c.args[0] for c in search.passages.call_args_list] == ["first", "third"]


class TestTheTool:
    def test_one_read_only_tool_is_offered(self, client):
        (tool,) = _post(client, "tools/list", **KEY).json()["result"]["tools"]

        assert tool["name"] == "search_documents"
        assert tool["annotations"] == {"readOnlyHint": True, "openWorldHint": False}
        assert tool["inputSchema"]["required"] == ["query"]
        assert list(tool["inputSchema"]["properties"]) == ["query"]

    @pytest.mark.parametrize(
        ("arguments", "field"),
        [({}, "query"), ({"query": ""}, "query"), ({"query": "x" * 5001}, "query"),
         ({"query": "  "}, "query"), ({"query": "€ % @"}, "query"),
         ({"query": "q", "workspace_id": OTHER_WORKSPACE}, "workspace_id")],
    )
    def test_bad_arguments_are_named_and_nothing_is_searched(self, client, search, arguments, field):
        result = _search(client, arguments).json()["result"]

        assert result["isError"] is True
        assert result["content"][0]["text"].startswith(f"Invalid arguments: {field}: ")
        search.passages.assert_not_called()

    def test_an_unknown_tool_is_a_protocol_error(self, client):
        assert _search(client, {}, name="delete_documents").json()["error"]["code"] == -32602

    def test_a_refusal_reaches_the_assistant_as_an_error(self, client, search):
        search.passages.side_effect = ServiceError(503, "Search is unavailable")

        result = _search(client, {"query": "q"}).json()["result"]

        assert result["isError"] is True
        assert result["content"][0]["text"] == "Search is unavailable"

    def test_an_unexpected_failure_says_nothing_about_its_cause(self, client, search):
        search.passages.side_effect = RuntimeError("password=hunter2")

        result = _search(client, {"query": "q"}).json()["result"]

        assert result["isError"] is True
        assert result["content"][0]["text"] == "Search failed"
