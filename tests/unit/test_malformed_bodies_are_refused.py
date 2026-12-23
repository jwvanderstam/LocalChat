"""A body that is not a JSON object is the caller's mistake on every writing route, never a 500.

The routes come from the application's own schema, so a new one that reads its body without
``read_body`` fails here. One that reads no body has to be named in ``_NO_BODY``.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.utils.auth import admin_headers, authorise_db

_ID = "11111111-1111-1111-1111-111111111111"
_HEADERS = {"Content-Type": "application/json", "X-Workspace-ID": _ID}

#: Writing routes that read no JSON body, or not before another check has refused.
_NO_BODY = {
    ("POST", "/api/connectors/{connector_id}/sync"),
    ("POST", "/api/connectors/{connector_id}/webhook"),  # its secret first; see below
    ("POST", "/api/documents/upload"),  # multipart
    ("POST", "/api/logout"),
    ("POST", "/api/plugins/reload"),
    ("POST", "/api/reranker/promote/{version_id}"),
    ("POST", "/api/reranker/rollback/{version_id}"),
    ("POST", "/api/reranker/train"),
    ("POST", "/mcp"),  # a workspace key first; the protocol library reads the body
}


def _routes(app: FastAPI) -> dict[tuple[str, str], str]:
    """Each writing route with a path its own id types accept, so that the handler runs."""
    routes = {}
    for path, operations in app.openapi()["paths"].items():
        for method, operation in operations.items():
            if method in {"post", "put", "patch"} or path == "/api/models/delete":
                url = path
                for parameter in operation.get("parameters", []):
                    value = "1" if parameter["schema"].get("type") == "integer" else _ID
                    url = url.replace(f"{{{parameter['name']}}}", value)
                routes[method.upper(), path] = url
    return routes


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(app.state, "db", authorise_db(MagicMock(), role="admin"))
    test_client = TestClient(app, raise_server_exceptions=False)
    test_client.headers.update(admin_headers() | _HEADERS)
    return test_client


@pytest.mark.parametrize("body", [b"{not json", b"[1]", b'"text"', b"null", b"\xff", b"[" * 100_000])
def test_every_writing_route_refuses_a_body_that_is_not_an_object(
    app: FastAPI, client: TestClient, body: bytes
) -> None:
    answers = {
        route: client.request(route[0], url, content=body).status_code
        for route, url in _routes(app).items()
        if route not in _NO_BODY
    }
    assert len(answers) > 20
    # Sign-in answers every failure alike.
    assert answers.pop(("POST", "/api/auth/login")) == 401
    assert {route: status for route, status in answers.items() if status != 400} == {}


def test_the_routes_that_read_no_body_exist(app: FastAPI) -> None:
    assert set(_routes(app)) >= _NO_BODY


@pytest.mark.parametrize(
    ("method", "path", "body", "message"),
    [
        ("POST", "/api/workspaces", {"name": 5}, "name: Input should be a valid string"),
        ("POST", "/api/workspaces", {"name": "  "}, "name is required"),
        ("POST", "/api/workspaces", {}, "name is required"),
        ("PUT", f"/api/workspaces/{_ID}", {"name": None}, "No valid fields provided"),
        ("POST", f"/api/workspaces/{_ID}/members", {"user_id": "nobody"}, "user_id: badly formed hexadecimal UUID string"),
        ("POST", f"/api/workspaces/{_ID}/keys", {"name": "bot", "role": "owner"}, "role: Input should be 'viewer' or 'editor'"),
        ("POST", "/api/connectors", {"sync_interval": 0}, "sync_interval: Input should be greater than or equal to 1"),
        ("POST", "/api/connectors", {"connector_type": "webhook", "config": {"secret": 5}}, "Invalid connector configuration"),
        ("POST", "/api/settings/rag", {"TOP_K_RESULTS": "many"}, "TOP_K_RESULTS: Input should be a valid number, unable to parse string as a number"),
        ("POST", "/api/models/active", {"model": "a/b"}, "model: Model name contains invalid characters"),
        ("POST", "/api/models/active", {}, "model is required"),
    ],
)
def test_the_refusal_names_the_field(
    client: TestClient, method: str, path: str, body: dict[str, object], message: str
) -> None:
    response = client.request(method, path, json=body)
    assert (response.status_code, response.json()) == (400, {"success": False, "message": message})


def test_the_refusal_never_repeats_a_password(client: TestClient) -> None:
    response = client.post("/api/users", json={"username": 5, "password": "short-pw"})
    assert (response.status_code, "short-pw" in response.text) == (400, False)


def test_a_caller_without_a_session_is_refused_before_the_body_is_read(app: FastAPI, client: TestClient) -> None:
    """The control for reading the body in the handler: a 400 here would answer a stranger."""
    stranger = TestClient(app, raise_server_exceptions=False)
    response = stranger.post("/api/workspaces", content="{not json", headers=_HEADERS)
    assert response.status_code == 401


def test_a_webhook_event_of_the_wrong_type_is_refused(app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.connectors.webhook import WebhookConnector

    secret = "a-webhook-secret-of-length"
    app.state.db.connectors.get.return_value = {
        "id": _ID, "connector_type": "webhook", "config": {"secret": secret}, "enabled": True,
    }
    registry = MagicMock()
    registry.get.return_value = WebhookConnector({"secret": secret})
    monkeypatch.setattr(app.state, "connector_registry", registry)

    def deliver(event: dict[str, object]) -> int:
        return client.post(
            f"/api/connectors/{_ID}/webhook", json=event, headers={"X-LocalChat-Secret": secret}
        ).status_code

    assert [
        deliver({"event_type": "deleted", "source_id": 7}),
        deliver({"event_type": "deleted"}),
        deliver({"event_type": "deleted", "source_id": "a.txt", "fetch_url": None}),
    ] == [400, 400, 200]


@pytest.mark.parametrize(
    ("secret", "sent", "status"),
    [
        ("a-webhook-secret-of-length", "gehéim".encode(), 403),
        ("een-gehéim-van-genoeg-lengte", b"wrong", 403),
        ("een-gehéim-van-genoeg-lengte", "een-gehéim-van-genoeg-lengte".encode(), 200),
    ],
)
def test_a_webhook_secret_outside_ascii_is_compared(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch, secret: str, sent: bytes, status: int
) -> None:
    """``compare_digest`` raises on such text, which answered a stranger with a 500."""
    from src.connectors.webhook import WebhookConnector

    app.state.db.connectors.get.return_value = {
        "id": _ID, "connector_type": "webhook", "config": {"secret": secret}, "enabled": True,
    }
    registry = MagicMock()
    registry.get.return_value = WebhookConnector({"secret": secret})
    monkeypatch.setattr(app.state, "connector_registry", registry)
    response = client.post(
        f"/api/connectors/{_ID}/webhook",
        json={"event_type": "deleted", "source_id": "a.txt"},
        headers={"X-LocalChat-Secret": sent},
    )
    assert response.status_code == status
