"""A question whose documents could not be searched is refused, not answered without them.

Retrieval returned an empty list when the embedding model did not answer, so chat told the
model that no documents matched and the reader got an ungrounded answer with no warning.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src.exceptions import EmbeddingGenerationError
from src.rag.cache import embedding_cache
from src.rag.planner import QueryPlan
from src.rag.retrieval import RetrievalResult, Retriever
from src.services import chat
from src.services.errors import ServiceError
from src.tools import tool_registry
from src.tools.executor import ToolExecutor
from src.utils.scope import request_scope
from tests.unit.test_api_routes_unit import _config_patch, _make_chat_app

pytestmark = pytest.mark.unit

FIELDS = {"message": "a question", "use_rag": True, "enhance": False, "conversation_id": None}
MULTI_HOP = QueryPlan(sub_questions=["first part?", "second part?"], estimated_hops=2)
UNANSWERED = (
    "Your documents could not be searched: the embedding model did not answer. "
    "Try again, or turn RAG off to ask without them."
)


def _retriever_without_embeddings() -> Retriever:
    embedding_cache.clear()
    ollama = MagicMock()
    ollama.get_embedding_model.return_value = "embedder"
    ollama.generate_embedding.return_value = (False, [])
    return Retriever(MagicMock(), ollama)


@pytest.mark.parametrize("plan", [None, MULTI_HOP], ids=["one query", "sub-questions"])
def test_retrieval_for_chat_refuses_when_nothing_could_be_embedded(plan):
    retriever = _retriever_without_embeddings()

    with pytest.raises(ServiceError) as refused:
        chat.retrieve_contexts(
            FIELDS, retriever, MagicMock(), [0], plan=plan, scope="ws-1",
        )

    assert (refused.value.status_code, refused.value.message) == (503, UNANSWERED)


def test_one_failed_sub_question_leaves_the_passages_of_the_other():
    def _retrieve(question: str, **_: object) -> list[RetrievalResult]:
        if question == "first part?":
            raise EmbeddingGenerationError("The query could not be embedded")
        return [RetrievalResult("text", "found.md", 0, 0.9, {"combined_score": 1.0}, 7)]

    processor = MagicMock()
    processor.retrieve_context.side_effect = _retrieve

    _, _, sources = chat.retrieve_contexts(
        FIELDS, processor, MagicMock(), [0], plan=MULTI_HOP, scope="ws-1",
    )

    assert [s["filename"] for s in sources] == ["found.md"]


@pytest.mark.parametrize("plan", [None, MULTI_HOP], ids=["one query", "sub-questions"])
def test_a_database_error_reaches_the_caller_without_its_text(plan):
    processor = MagicMock()
    processor.retrieve_context.side_effect = RuntimeError('relation "document_chunks" is locked')

    with pytest.raises(ServiceError) as refused:
        chat.retrieve_contexts(FIELDS, processor, MagicMock(), [0], plan=plan, scope="ws-1")

    assert (refused.value.status_code, refused.value.message) == (500, "Your documents could not be searched.")


def test_the_chat_route_returns_the_reason_and_generates_nothing():
    app, client = _make_chat_app()
    app.state.doc_processor.retrieve_context.side_effect = EmbeddingGenerationError("down")

    with _config_patch():
        response = client.post("/api/chat", json={"message": "what is X", "use_rag": True})

    assert (response.status_code, response.json()["message"]) == (503, UNANSWERED)
    app.state.ollama_client.generate_chat_response.assert_not_called()


def test_the_search_tool_reports_the_failure_to_the_model(monkeypatch):
    monkeypatch.setattr("src.rag.doc_processor", _retriever_without_embeddings())

    with request_scope("ws-1"):
        result = ToolExecutor(MagicMock(), tool_registry)._run_tool(
            "search_documents", {"query": "anything"}
        )

    assert result == "Tool error: The query could not be embedded"
