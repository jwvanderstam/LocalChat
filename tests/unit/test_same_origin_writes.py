"""A browser's write from another origin is refused, whatever its body claims to be.

``SameSite=Strict`` sends the session cookie to another port or a sibling host name, and
such a page needs no preflight for a form, an upload or a ``text/plain`` body.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src import config
from src.app_fastapi import create_app
from tests.utils.auth import admin_headers, authenticated_state

pytestmark = pytest.mark.unit

_HERE = "http://testserver"


@pytest.fixture
def client() -> TestClient:
    app = create_app(config_override={"TESTING": True})
    app.state = authenticated_state(role="admin")
    app.state.db.users.create.return_value = "new-id"
    return TestClient(app, headers=admin_headers())


def _post(client: TestClient, headers: dict[str, str]):
    # What a page elsewhere can send without a preflight: JSON labelled as text.
    return client.post(
        "/api/users",
        content=b'{"username": "x", "password": "long-enough-password", "role": "admin"}',
        headers={"Content-Type": "text/plain", **headers},
    )


@pytest.mark.parametrize("headers", [
    {"Origin": "http://testserver:3000", "Sec-Fetch-Site": "same-site"},
    {"Origin": "https://other.example", "Sec-Fetch-Site": "cross-site"},
    {"Origin": "http://testserver:3000"},  # plain HTTP: the browser sends no Sec-Fetch-Site
    {"Origin": "null"},
])
def test_a_write_from_another_origin_is_refused_before_it_happens(client, headers):
    response = _post(client, headers)
    assert response.status_code == 403
    client.app.state.db.users.create.assert_not_called()


@pytest.mark.parametrize("headers", [
    {},  # not a browser: curl, n8n, a webhook sender
    {"Origin": _HERE},
    {"Origin": _HERE, "Sec-Fetch-Site": "same-origin"},
    # A TLS proxy that rewrites Host: the browser's own verdict counts.
    {"Origin": "https://public.example", "Sec-Fetch-Site": "same-origin"},
])
def test_a_write_from_here_or_from_no_browser_goes_through(client, headers):
    assert _post(client, headers).status_code == 201


def test_a_read_from_another_origin_is_left_to_the_browser(client):
    response = client.get("/api/users/me", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 200


def test_a_configured_cors_origin_may_write(client, monkeypatch):
    monkeypatch.setattr(config, "CORS_ENABLED", True)
    monkeypatch.setattr(config, "CORS_ORIGINS", ["https://app.example"])
    headers = {"Origin": "https://app.example", "Sec-Fetch-Site": "cross-site"}
    assert _post(client, headers).status_code == 201
