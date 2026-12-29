"""The model comparison's verdicts, and what each model under test is sent."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "eval_models", Path(__file__).resolve().parents[2] / "scripts" / "eval_models.py"
)
assert _SPEC
assert _SPEC.loader
em = importlib.util.module_from_spec(_SPEC)
sys.modules["eval_models"] = em
_SPEC.loader.exec_module(em)

pytestmark = pytest.mark.unit


def _case(n: int, found: bool, rank: int | None = 1, language: str = "nl") -> dict:
    return {"id": n, "language": language, "rank": rank, "proof_in_context": found}


def _arm(embedder: str, reranker: str, results: list[dict], floors: str = "shipped") -> dict:
    return {"embedder": embedder, "reranker": reranker, "floors": floors, "results": results}


@pytest.mark.parametrize(
    ("better", "worse", "p"), [(0, 0, 1.0), (5, 5, 1.0), (6, 0, 0.03125), (0, 6, 0.03125), (9, 1, 0.021484375)]
)
def test_sign_test_is_the_exact_two_sided_binomial(better, worse, p):
    assert em.sign_test(better, worse) == pytest.approx(p)


def test_paired_counts_only_the_questions_the_arms_disagree_on():
    arm = [_case(1, True), _case(2, True), _case(3, False), _case(4, True)]
    baseline = [_case(4, True), _case(3, True), _case(2, False), _case(1, False)]
    assert em.paired(arm, baseline) == (2, 1)


def test_paired_refuses_arms_that_scored_different_cases():
    arm, baseline = [_case(1, True)], [_case(2, True)]
    with pytest.raises(ValueError, match="same cases"):
        em.paired(arm, baseline)


def test_render_puts_the_best_pair_first_and_compares_it_with_what_ships():
    arms = [
        _arm("nomic", "minilm", [_case(1, True), _case(2, False), _case(3, False, None, "en")]),
        _arm("bge-m3", "horizon", [_case(1, True), _case(2, True), _case(3, True, 2, "en")]),
    ]
    rows = [line for line in em.render(arms).splitlines() if line.startswith(("| nomic", "| bge"))]
    assert rows == [
        "| bge-m3 | horizon | 1.000 | 0.667 | 1.000 | 0.833 | 2/2 | 1/1 | +2 / -0 | 0.500 |",
        "| nomic | minilm | 0.333 | 0.667 | 0.667 | 0.667 | 1/2 | 0/1 | +0 / -0 | 1.000 |",
    ]


def _client(embedder: str, vectors: list[list[float]]):
    client = em.make_client(em.EMBEDDERS[embedder])
    client._session = MagicMock()
    client._session.post.return_value.json.return_value = {"embeddings": vectors}
    return client


def _sent(client) -> list[str]:
    return client._session.post.call_args.kwargs["json"]["input"]


def test_queries_and_passages_each_get_their_own_prefix():
    client = _client("nomic-prefixed", [[0.1] * 768])
    assert client.generate_embedding("ignored", "wat kost het") == (True, [0.1] * 768)
    assert _sent(client) == ["search_query: wat kost het"]

    client = _client("nomic-prefixed", [[0.1] * 768, [0.2] * 768])
    assert client.generate_embeddings_batch("ignored", ["a", "b"]) == [[0.1] * 768, [0.2] * 768]
    assert _sent(client) == ["search_document: a", "search_document: b"]


def test_the_baseline_is_embedded_as_the_application_does_it_without_a_prefix():
    client = _client("nomic", [[0.1] * 768])
    client.generate_embedding("ignored", "wat kost het")
    assert _sent(client) == ["wat kost het"]


def test_a_vector_of_the_wrong_width_is_recorded_as_a_failure():
    client = _client("bge-m3", [[0.1] * 768])
    with pytest.raises(ValueError, match="1024"):
        client.generate_embeddings_batch("ignored", ["a"])
    assert "1024" in client.failure


@pytest.fixture
def reranker(monkeypatch):
    model = MagicMock()
    model.predict.side_effect = lambda pairs, activation_fn: [float(len(p)) for _, p in pairs]
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=lambda *a, **k: model))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(nn=SimpleNamespace(Identity=lambda: "raw")))
    return em.Reranker("any"), model


def test_reranker_asks_for_raw_scores_and_scores_each_pair_once(reranker):
    subject, model = reranker
    assert subject.score("q", ["a", "bbb"]) == [1.0, 3.0]
    assert subject.score("q", ["bbb", "cc"]) == [3.0, 2.0]
    assert [c.args[0] for c in model.predict.call_args_list] == [[("q", "a"), ("q", "bbb")], [("q", "cc")]]
    assert model.predict.call_args.kwargs == {"activation_fn": "raw"}


def test_reranker_records_a_failure_that_retrieval_would_swallow(reranker):
    subject, model = reranker
    model.predict.side_effect = lambda pairs, activation_fn: [float("nan")]
    with pytest.raises(ValueError, match="not a number"):
        subject.score("q", ["a"])
    assert "not a number" in subject.failure


def test_only_an_evaluation_database_is_ever_prepared(monkeypatch):
    monkeypatch.setattr("src.config.PG_DB", "rag_db")
    with pytest.raises(SystemExit, match="refusing to use rag_db"):
        em.prepare_database(1024)


def test_cases_are_searched_inside_the_workspace_like_a_chat(monkeypatch):
    from src.rag.processor import doc_processor

    scopes = []

    def retrieve(question, *, scope):
        scopes.append(scope)
        return []

    monkeypatch.setattr(doc_processor, "retrieve_context", retrieve)
    case = {"id": 1, "question": "q", "reference_answer": "a", "source": "s.md", "proof": "proof"}
    em.score_cases([case], "workspace-a")
    assert scopes == ["workspace-a"]


def test_run_gives_each_model_its_own_database_and_drops_only_those(tmp_path, monkeypatch):
    children, dropped = [], []

    def child(command, env, **_):
        children.append(env["PG_DB"])
        name = command[command.index("--one") + 1]
        (tmp_path / f"{name}.json").write_text(json.dumps({
            "embedder": name, "documents": 1, "passages": 1, "findable": 1, "cases": 1,
            "ingest_seconds": 1, "rerank_cpu_seconds": {}, "arms": [_arm(name, "none", [_case(1, True)])],
        }))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(em, "missing_models", lambda names: [])
    monkeypatch.setattr(em.subprocess, "run", child)
    monkeypatch.setattr(em, "drop_databases", dropped.extend)
    args = SimpleNamespace(
        out=tmp_path, cases=Path("c"), corpus=Path("d"), embedders=["nomic", "bge-m3"],
        rerankers=["none"], keep_databases=False,
    )
    assert em.cmd_run(args) == 0
    assert children == ["localchat_eval_nomic", "localchat_eval_bge_m3"]
    assert dropped == ["nomic", "bge-m3"]
