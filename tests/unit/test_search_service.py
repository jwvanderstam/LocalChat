"""`SearchService` — what an assistant is told when retrieval finds something, little, or nothing."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src.rag.retrieval import RetrievalResult, Retriever
from src.services.errors import ServiceError
from src.services.search import NO_MATCH, WEAK_MATCH, SearchService

pytestmark = pytest.mark.unit


def _hit(filename: str, text: str, *, low_relevance: bool = False) -> RetrievalResult:
    return RetrievalResult(text, filename, 0, 0.8, {"page_number": 4, "low_relevance": low_relevance}, 1)


def _service(results: list[RetrievalResult], *, model: str | None = "embedder", embeds: bool = True):
    ollama = MagicMock()
    ollama.get_embedding_model.return_value = model
    ollama.generate_embedding.return_value = (embeds, [0.1] if embeds else [])
    processor = MagicMock()
    processor.retrieve_context.return_value = results
    processor.format_context_for_llm.side_effect = Retriever(MagicMock(), ollama).format_context_for_llm
    return SearchService(processor, ollama), processor


def test_passages_are_fenced_and_name_their_file_and_page():
    service, _ = _service([_hit("leave.pdf", "Staff get 25 days."), _hit("travel.md", "Book by rail.")])

    text = service.passages("holidays", "ws-1")

    assert '<document source="leave.pdf">\n[Passage (p. 4)]\nStaff get 25 days.' in text
    assert '<document source="travel.md">\n[Passage (p. 4)]\nBook by rail.' in text
    assert not text.startswith(WEAK_MATCH)


def test_the_search_runs_in_the_authorised_scope_on_the_cleaned_query():
    service, processor = _service([_hit("a.md", "text")])

    service.passages("  two   words ", "ws-1")

    processor.retrieve_context.assert_called_once_with("two words", scope="ws-1")


def test_only_weak_passages_are_announced_as_weak():
    service, _ = _service([_hit("a.md", "text", low_relevance=True)])

    assert service.passages("q", "ws-1").startswith(WEAK_MATCH)


def test_one_strong_passage_is_enough_to_drop_the_warning():
    service, _ = _service([_hit("a.md", "weak", low_relevance=True), _hit("b.md", "strong")])

    assert WEAK_MATCH not in service.passages("q", "ws-1")


def test_no_match_is_said_in_words():
    service, _ = _service([])

    assert service.passages("q", "ws-1") == NO_MATCH


@pytest.mark.parametrize(("model", "embeds"), [(None, True), ("embedder", False)])
def test_a_search_that_could_not_run_is_not_reported_as_empty(model, embeds):
    service, _ = _service([], model=model, embeds=embeds)

    with pytest.raises(ServiceError) as refused:
        service.passages("q", "ws-1")

    assert refused.value.status_code == 503
