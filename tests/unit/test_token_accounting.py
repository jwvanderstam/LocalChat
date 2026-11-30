"""OBS-1a — every model call is counted by tokens, labelled by model and path only.

The Ollama half runs the real client against `tests/utils/fake_ollama.py` in-process
(`httpx.ASGITransport`, no socket), so the counts come from the same final `done`
object a real Ollama sends. The stub reports one token per word: the system and user
messages below are 3 + 3 = 6 prompt words, and the reply
"Based on the provided context, what is pgvector" is 8 words.
"""

import httpx
import pytest

from src import monitoring
from src.ollama_client import OllamaClient
from tests.utils.fake_ollama import create_app

pytestmark = pytest.mark.unit

MODEL = "llama3.2:latest"
MESSAGES = [
    {"role": "system", "content": "You are helpful"},
    {"role": "user", "content": "what is pgvector"},
]
LOCAL = f'model="{MODEL}",path="local"'


@pytest.fixture
def metrics(monkeypatch):
    collector = monitoring.MetricsCollector()
    monkeypatch.setattr(monitoring, "_metrics", collector)
    return collector


@pytest.fixture
def ollama():
    client = OllamaClient(base_url="http://fake-ollama")
    client._async_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()))
    return client


async def _stream(client: OllamaClient) -> str:
    return "".join([c async for c in client.generate_chat_response(MODEL, MESSAGES, stream=True)])


async def test_two_streamed_chats_add_exactly_the_tokens_ollama_reported(ollama, metrics):
    await _stream(ollama)
    await _stream(ollama)

    counters = metrics.get_metrics()["counters"]
    assert (
        counters[f"llm_calls_total{{{LOCAL}}}"],
        counters[f"llm_prompt_tokens_total{{{LOCAL}}}"],
        counters[f"llm_completion_tokens_total{{{LOCAL}}}"],
    ) == (2, 12, 16)


async def test_non_streamed_and_tool_completions_are_counted_too(ollama, metrics):
    [_ async for _ in ollama.generate_chat_response(MODEL, MESSAGES, stream=False)]
    await ollama.generate_chat_completion(MODEL, MESSAGES)

    counters = metrics.get_metrics()["counters"]
    assert (counters[f"llm_prompt_tokens_total{{{LOCAL}}}"],
            counters[f"llm_completion_tokens_total{{{LOCAL}}}"]) == (12, 16)


async def test_token_counters_carry_only_the_model_and_path_labels(ollama, metrics):
    await _stream(ollama)

    llm_keys = {k for k in metrics.get_metrics()["counters"] if k.startswith("llm_")}
    assert llm_keys == {
        f"llm_calls_total{{{LOCAL}}}",
        f"llm_prompt_tokens_total{{{LOCAL}}}",
        f"llm_completion_tokens_total{{{LOCAL}}}",
    }


async def test_prometheus_export_carries_the_token_totals(ollama, metrics):
    await _stream(ollama)

    lines = monitoring.export_prometheus_metrics().splitlines()
    assert "# TYPE llm_prompt_tokens_total counter" in lines
    assert f"llm_prompt_tokens_total{{{LOCAL}}} 6" in lines
    assert f"llm_completion_tokens_total{{{LOCAL}}} 8" in lines
