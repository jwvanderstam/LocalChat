"""The LLM's retrieval tools search the scope of the request they are answering."""

from __future__ import annotations

import pytest

from src.utils.scope import (
    ALL_WORKSPACES,
    ScopeUnavailableError,
    current_request_scope,
    request_scope,
)

WS = "11111111-1111-1111-1111-111111111111"
OTHER_WS = "22222222-2222-2222-2222-222222222222"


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
