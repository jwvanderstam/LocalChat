"""The MCP endpoint end to end: a real MCP client, a running LocalChat, Postgres.

The servers this endpoint replaced answered their health checks while no search worked, so
every test here ends in a search or in a client that could not make one. Both protocol
generations are driven: the stateless one, and the handshake most clients still open with.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from tests.e2e.conftest import ADMIN_PASSWORD, ADMIN_USERNAME, live_server, server_env  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.db, pytest.mark.slow]

PROTOCOLS = pytest.mark.parametrize("mode", ["2026-07-28", "auto", "legacy"])


@dataclass
class Workspace:
    id: str
    key: str
    key_id: str


@pytest.fixture(scope="module")
def admin(live_server: str) -> Iterator[httpx.Client]:  # noqa: F811
    with httpx.Client(base_url=live_server, timeout=60) as session:
        signed_in = session.post(
            "/api/auth/login", json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD}
        )
        assert signed_in.status_code == 200, signed_in.text
        yield session


def _workspace(admin: httpx.Client, filename: str, text: str) -> Workspace:
    created = admin.post("/api/workspaces", json={"name": f"mcp-{uuid.uuid4().hex[:8]}"})
    workspace_id = created.json()["workspace"]["id"]
    uploaded = admin.post(
        "/api/documents/upload",
        headers={"X-Workspace-ID": workspace_id},
        files={"files": (filename, text.encode(), "text/plain")},
    )
    assert uploaded.status_code == 200, uploaded.text
    key = admin.post(f"/api/workspaces/{workspace_id}/keys", json={"name": "mcp", "role": "viewer"}).json()
    return Workspace(workspace_id, key["key"], key["info"]["id"])


@pytest.fixture(scope="module")
def leave(admin) -> Workspace:
    return _workspace(admin, "leave.txt", "Employees receive twenty five vacation days each calendar year.")


@pytest.fixture(scope="module")
def travel(admin) -> Workspace:
    return _workspace(admin, "travel.txt", "Employees book vacation travel by train within Europe.")


async def _search(base_url: str, key: str, query: str, mode: str = "auto"):
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}, timeout=60) as http,
        Client(streamable_http_client(f"{base_url}/mcp", http_client=http), mode=mode) as client,
    ):
        assert [t.name for t in (await client.list_tools()).tools] == ["search_documents"]
        return await client.call_tool("search_documents", {"query": query})


@PROTOCOLS
async def test_a_client_gets_the_passage_and_its_source(live_server, leave, mode):  # noqa: F811
    result = await _search(live_server, leave.key, "How many vacation days do employees receive?", mode)

    assert not result.is_error
    assert '<document source="leave.txt">' in result.content[0].text
    assert "twenty five vacation days" in result.content[0].text


async def test_each_key_reads_only_its_own_workspace(live_server, leave, travel):  # noqa: F811
    question = "vacation employees"

    from_leave = (await _search(live_server, leave.key, question)).content[0].text
    from_travel = (await _search(live_server, travel.key, question)).content[0].text

    assert "leave.txt" in from_leave
    assert "travel.txt" not in from_leave
    assert "travel.txt" in from_travel
    assert "leave.txt" not in from_travel


async def test_a_revoked_key_stops_working_at_once(live_server, admin):  # noqa: F811
    workspace = _workspace(admin, "notes.txt", "The quarterly review happens in March.")
    assert "March" in (await _search(live_server, workspace.key, "quarterly review")).content[0].text

    revoked = admin.delete(f"/api/workspaces/{workspace.id}/keys/{workspace.key_id}")
    assert revoked.status_code == 200, revoked.text

    refused = httpx.post(f"{live_server}/mcp", headers={"Authorization": f"Bearer {workspace.key}"}, json={})
    assert refused.status_code == 401
