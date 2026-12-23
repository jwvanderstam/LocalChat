"""RATELIMIT_GENERAL reaches every route of the real application.

It reached none for a while: slowapi's middleware could not find the routes of an included
router, and a test on a hand-built application could not see that.
"""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from limits import parse
from limits.errors import StorageError
from slowapi import Limiter
from slowapi.util import get_remote_address

from src import config
from src.app_fastapi import create_app
from src.security_fastapi import limiter
from tests.utils.auth import auth_headers, authenticated_state

pytestmark = pytest.mark.unit

GENERAL = parse(config.RATELIMIT_GENERAL).amount
LOGIN = parse(config.RATELIMIT_LOGIN).amount


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    was_enabled = limiter.enabled
    monkeypatch.setattr(config, "RATELIMIT_ENABLED", True)
    app = create_app()
    app.state.db = authenticated_state().db
    limiter.reset()
    yield TestClient(app, raise_server_exceptions=False)
    limiter.reset()
    limiter.enabled = was_enabled


@pytest.mark.parametrize("path", ["/api/workspaces", "/api/documents/list", "/login"])
def test_a_route_without_its_own_limit_is_refused_past_the_general_one(client, path):
    statuses = [client.get(path).status_code for _ in range(GENERAL + 1)]
    assert statuses.index(429) == GENERAL


def test_each_path_has_its_own_budget(client):
    for _ in range(GENERAL + 1):
        client.get("/login")
    assert client.get("/api/workspaces").status_code == 401


def test_a_decorated_route_keeps_its_own_limit(client):
    body = {"username": "nobody", "password": "wrong-password"}
    statuses = [client.post("/api/auth/login", json=body).status_code for _ in range(LOGIN + 1)]
    assert statuses.index(429) == LOGIN


def test_a_decorated_route_may_allow_more_than_the_general_limit(client, monkeypatch):
    stricter = Limiter(key_func=get_remote_address, default_limits=["3 per minute"])
    monkeypatch.setattr(limiter, "_default_limits", stricter._default_limits)
    body = {"username": "nobody", "password": "wrong-password"}
    statuses = {client.post("/api/auth/login", json=body).status_code for _ in range(LOGIN)}
    assert 429 not in statuses


def test_counting_does_not_run_on_the_event_loop(client, monkeypatch):
    """A Redis that hangs would otherwise stop every other request too."""
    on_the_loop = []

    def hit(*_args, **_kwargs) -> bool:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            on_the_loop.append(False)
        else:
            on_the_loop.append(True)
        return True

    monkeypatch.setattr(limiter._limiter, "hit", hit)
    client.get("/login")
    assert on_the_loop == [False]


@pytest.mark.parametrize("path", ["/api/health", "/api/status"])
def test_a_polled_route_is_never_refused(client, path):
    statuses = {client.get(path, headers=auth_headers()).status_code for _ in range(GENERAL + 1)}
    assert 429 not in statuses


def test_a_storage_that_is_down_still_limits_and_fails_no_request(client, monkeypatch):
    monkeypatch.setattr(limiter, "_storage_dead", False)
    monkeypatch.setattr(limiter._limiter, "hit", MagicMock(side_effect=StorageError(OSError("down"))))
    monkeypatch.setattr(limiter._storage, "check", lambda: False)
    limiter._fallback_storage.reset()
    statuses = [client.get("/login").status_code for _ in range(GENERAL + 1)]
    assert statuses == [200] * GENERAL + [429]
