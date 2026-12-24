"""Questions, answers, passages and memories stay out of the log at every level."""

from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.db.documents import DocumentsRepository
from src.memory.extractor import MemoryExtractor
from src.rag.cache import embedding_cache
from src.rag.planner import QueryPlanner
from src.rag.retrieval import Retriever
from src.rag.web_search import WebSearchProvider
from src.tools.executor import ToolExecutor
from src.tools.registry import ToolRegistry
from src.utils.logging_config import _NOISY_THIRD_PARTY
from tests.unit.test_api_routes_unit import _config_patch, _make_chat_app

pytestmark = pytest.mark.unit

SECRET = "zebrafish"


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.DEBUG)
    return caplog


def _logged(log, expected: str) -> None:
    """The step was logged (so the test reached it), without the secret."""
    assert expected in log.text
    assert SECRET not in log.text.lower()


def _model_saying(text: str) -> MagicMock:
    async def _reply(*_args, **_kwargs):
        yield text

    client = MagicMock()
    client.generate_chat_response = _reply
    client.generate_embedding.return_value = (True, [0.1])
    return client


def test_a_chat_request(log):
    _, client = _make_chat_app(chunks=[SECRET])
    with _config_patch():
        response = client.post("/api/chat", json={"message": f"who is {SECRET}?", "use_rag": False})
    assert SECRET in response.text
    _logged(log, "[CHAT API] Request")


def test_retrieval(log):
    embedding_cache.clear()
    ollama = _model_saying("")
    db = MagicMock()
    db.documents.search_similar.return_value = [(f"about {SECRET}", "a.md", 0, 0.9, {}, 1)]
    db.documents.search_lexical.return_value = []
    results = Retriever(db, ollama).retrieve_context(f"who is {SECRET}?", scope="ws-1")
    assert [r.chunk_text for r in results] == [f"about {SECRET}"]
    _logged(log, "[RAG] Retrieve context")


def test_a_tool_call_and_its_result(log):
    registry = ToolRegistry()
    registry.register(
        name="repeat", description="",
        parameters={"type": "object", "properties": {"text": {"type": "string"}}},
    )(lambda text: text)
    assert ToolExecutor(MagicMock(), registry)._run_tool("repeat", {"text": SECRET}) == SECRET
    _logged(log, "[TOOLS] Result (repeat)")


@pytest.mark.parametrize(("tool", "arguments"), [
    ("calculate", {"expression": SECRET}),
    ("search_documents", {"query": SECRET}),
])
def test_the_built_in_tools(log, monkeypatch, tool, arguments):
    from src.tools import tool_registry
    from src.utils.scope import request_scope

    monkeypatch.setattr("src.rag.doc_processor", MagicMock(retrieve_context=MagicMock(return_value=[])))
    with request_scope("ws-1"):
        ToolExecutor(MagicMock(), tool_registry)._run_tool(tool, arguments)
    _logged(log, f"[TOOLS] Calling: {tool}")


def test_a_web_search_that_fails_with_the_query_in_its_error(log, monkeypatch):
    ddgs = MagicMock()
    ddgs.return_value.__enter__.return_value.text.side_effect = RuntimeError(f"https://search/?q={SECRET}")
    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=ddgs))
    assert WebSearchProvider().search(SECRET) == []
    _logged(log, "DuckDuckGo search failed: RuntimeError")


async def test_a_plan_the_model_wrote_as_prose(log):
    assert await QueryPlanner().plan(SECRET, "m", _model_saying(f"about {SECRET}")) is None
    _logged(log, "[Planner] Planning failed")


async def test_memories_the_model_wrote_as_prose(log):
    assert await MemoryExtractor._call_llm(SECRET, "m", _model_saying(f"about {SECRET}")) == []
    _logged(log, "[Memory] No JSON array")


def test_a_duplicate_memory(log):
    db = MagicMock()
    db.memories.is_duplicate.return_value = True
    assert not MemoryExtractor()._try_persist_memory_item({"content": SECRET}, "c", _model_saying(""), db, "ws-1")
    _logged(log, "[Memory] Skipping")


def test_a_text_search_over_the_chunks(log):
    DocumentsRepository(MagicMock()).search_text(SECRET, scope="ws-1")
    _logged(log, "chunks by text")


def test_the_web_search_libraries_are_quiet():
    assert {"ddgs", "primp"} <= set(_NOISY_THIRD_PARTY)
