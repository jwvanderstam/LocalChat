"""Enabling MCP must not widen what a chat can read, and the server must not be open.

Retrieval once left the application for an MCP server that dropped the workspace, and the
servers had no authentication (audit C3). Retrieval no longer goes through MCP at all, and
the one server that remains holds no credential but the token callers present to it.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from mcp_servers.base import MCPServer
from src.utils.scope import (
    ALL_WORKSPACES,
    ScopeUnavailableError,
    current_request_scope,
    request_scope,
)

WS = "11111111-1111-1111-1111-111111111111"
OTHER_WS = "22222222-2222-2222-2222-222222222222"
TOKEN = "a-shared-secret"


@pytest.mark.unit
class TestTheServersAreNotOpen:
    """A server holds no session and no user, so the token is all there is."""

    def _server(self) -> MCPServer:
        srv = MCPServer("fixture")
        srv.register_tool(
            name="echo",
            description="echo",
            input_schema={"type": "object", "properties": {}},
            handler=lambda: {"ok": True},
        )
        return srv

    def test_an_unconfigured_server_serves_nobody(self, monkeypatch):
        """Unset is closed, not open — the opposite would restore the finding."""
        monkeypatch.setattr("mcp_servers.base._AUTH_TOKEN", "")
        client = TestClient(self._server().get_asgi_app())
        resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 401

    def test_a_configured_server_still_refuses_the_wrong_token(self, monkeypatch):
        monkeypatch.setattr("mcp_servers.base._AUTH_TOKEN", TOKEN)
        client = TestClient(self._server().get_asgi_app())
        client.headers.update({"Authorization": "Bearer wrong"})
        resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 401

    def test_the_right_token_is_accepted(self, monkeypatch):
        """The negative space: refusing everything would satisfy the two above."""
        monkeypatch.setattr("mcp_servers.base._AUTH_TOKEN", TOKEN)
        client = TestClient(self._server().get_asgi_app())
        client.headers.update({"Authorization": f"Bearer {TOKEN}"})
        resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 200
        assert resp.json()["result"]["tools"][0]["name"] == "echo"

    def test_a_bare_token_without_the_bearer_scheme_is_refused(self, monkeypatch):
        monkeypatch.setattr("mcp_servers.base._AUTH_TOKEN", TOKEN)
        client = TestClient(self._server().get_asgi_app())
        client.headers.update({"Authorization": TOKEN})
        resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 401


@pytest.mark.unit
class TestEnablingMcpDoesNotWidenTheScope:
    """The flag moves web search out of the process, and nothing else."""

    def test_retrieval_stays_in_process_with_the_callers_scope(self, monkeypatch):
        from src.services import chat

        registry = MagicMock()
        monkeypatch.setattr("src.mcp_client.mcp_registry", registry)
        monkeypatch.setattr(chat.config, "MCP_ENABLED", True)
        doc_processor = MagicMock()
        doc_processor.retrieve_context.return_value = []

        chat.get_rag_context("q", doc_processor, [0], scope=WS)

        assert doc_processor.retrieve_context.call_args.kwargs["scope"] == WS
        assert registry.mock_calls == []


@pytest.mark.unit
class TestTheServerHoldsNoCredentials:
    """It fetches pages from the open internet, so what it holds is what an attacker gets."""

    def test_no_mcp_service_is_handed_a_secret_but_its_own_token(self):
        yaml = pytest.importorskip("yaml", reason="PyYAML parses the compose file")
        compose = yaml.safe_load((Path(__file__).parents[2] / "docker-compose.yml").read_text(encoding="utf-8"))
        environments = {
            name: service["environment"]
            for name, service in compose["services"].items()
            if "mcp" in service.get("profiles", [])
        }
        assert environments == {
            "mcp-web-search": {
                "SECRET_KEY": "unused-by-this-server",
                "JWT_SECRET_KEY": "unused-by-this-server",
                "MCP_AUTH_TOKEN": "${MCP_AUTH_TOKEN:-}",
            }
        }


@pytest.mark.unit
class TestToolsReadTheRequestScope:
    """The LLM calls these mid-answer, so there is no argument to carry a workspace."""

    def test_the_bound_scope_is_what_they_read(self):
        with request_scope(WS):
            assert current_request_scope() == WS

    def test_nesting_restores_the_outer_scope(self):
        with request_scope(WS):
            with request_scope(OTHER_WS):
                assert current_request_scope() == OTHER_WS
            assert current_request_scope() == WS

    def test_reading_it_unbound_raises_rather_than_meaning_everything(self):
        with pytest.raises(ScopeUnavailableError):
            current_request_scope()

    def test_an_admin_scope_is_said_out_loud(self):
        """Installation-wide is reachable, but only by naming it."""
        with request_scope(ALL_WORKSPACES):
            assert current_request_scope() is ALL_WORKSPACES

    def test_the_document_search_tool_refuses_outside_a_request(self):
        from src.tools.registry import tool_registry

        with pytest.raises(ScopeUnavailableError):
            tool_registry.execute("search_documents", {"query": "anything"})
