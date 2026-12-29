"""
Tests for hybrid scoring and deduplication in Retriever.

These tests verify the scoring math and deduplication window logic as
standalone unit tests — no database or Ollama required.
"""

import os
from unittest.mock import MagicMock, patch

import pytest

# src/config.py raises at import time if PG_PASSWORD is missing.
# Set a test sentinel so collection succeeds without a real database.
os.environ.setdefault("PG_PASSWORD", "test-sentinel")

from src.rag.retrieval import Retriever
from src.utils.scope import ALL_WORKSPACES


@pytest.fixture
def retriever():
    return Retriever(db=None, ollama_client=None)


def _result(filename, chunk_index, semantic_score=0.8, text="some chunk content here"):
    return {
        "chunk_text": text,
        "filename": filename,
        "chunk_index": chunk_index,
        "semantic_score": semantic_score,
        "lexical_score": 0.0,
        "combined_score": semantic_score,
        "metadata": {},
    }


def _results_dict(*args):
    """Build the dict[chunk_id → result] structure used by _merge_semantic_and_lexical."""
    d = {}
    for r in args:
        d[f"{r['filename']}:{r['chunk_index']}"] = r
    return d


def _semantic_row(filename, chunk_index, similarity, chunk_id=1, text="some chunk content here"):
    """Row shape returned by db.documents.search_similar."""
    return (text, filename, chunk_index, similarity, {}, chunk_id)


def _lexical_row(filename, chunk_index, score, chunk_id=1, text="some chunk content here"):
    """Row shape returned by db.documents.search_lexical."""
    return (text, filename, chunk_index, score, {}, chunk_id)


# ---------------------------------------------------------------------------
# _merge_semantic_and_lexical
# ---------------------------------------------------------------------------

class TestMergeSemanticAndLexical:
    def test_a_chunk_in_both_arms_keeps_the_score_of_each(self, retriever):
        merged = retriever._merge_semantic_and_lexical(
            [_semantic_row("a.pdf", 0, 0.8)], [_lexical_row("a.pdf", 0, 0.4)], {}
        )

        assert (merged[1]["semantic_score"], merged[1]["lexical_score"]) == (0.8, 0.4)
        assert merged[1]["in_semantic_arm"] is True

    def test_a_lexical_only_chunk_carries_its_similarity_but_not_a_semantic_place(self, retriever):
        merged = retriever._merge_semantic_and_lexical(
            [_semantic_row("a.pdf", 0, 0.8)], [_lexical_row("code.pdf", 3, 0.9, chunk_id=9)], {9: 0.6}
        )

        assert (merged[9]["semantic_score"], merged[9]["lexical_score"]) == (0.6, 0.9)
        assert merged[9]["in_semantic_arm"] is False


# ---------------------------------------------------------------------------
# _fuse_ranks — each arm counts by the place it gives a chunk, never by its score
# ---------------------------------------------------------------------------

def _fused(retriever, semantic, lexical, similarity=None) -> dict[int, float]:
    merged = retriever._merge_semantic_and_lexical(semantic, lexical, similarity or {})
    retriever._fuse_ranks(merged)
    return {chunk_id: c["combined_score"] for chunk_id, c in merged.items()}


class TestFuseRanks:
    def test_a_chunk_scores_the_sum_of_its_reciprocal_ranks(self, retriever):
        scores = _fused(
            retriever,
            [_semantic_row("a.pdf", 0, 0.8, chunk_id=1), _semantic_row("b.pdf", 0, 0.6, chunk_id=2)],
            [_lexical_row("b.pdf", 0, 0.9, chunk_id=2), _lexical_row("c.pdf", 0, 0.5, chunk_id=3)],
        )

        assert scores == pytest.approx({1: 1 / 61, 2: 1 / 62 + 1 / 61, 3: 1 / 62})

    def test_a_lexical_only_chunk_gets_no_semantic_place_for_its_similarity(self, retriever):
        scores = _fused(
            retriever,
            [_semantic_row("a.pdf", 0, 0.5, chunk_id=1)],
            [_lexical_row("b.pdf", 0, 0.9, chunk_id=2)],
            {2: 0.7},
        )

        assert scores == pytest.approx({1: 1 / 61, 2: 1 / 61})

    def test_many_lexical_hits_do_not_crowd_out_the_best_semantic_ones(self, retriever):
        """The defect: 60 hits on common words with high lexical scores took nearly every
        place in the pool, so the passage with the answer never met the cross-encoder."""
        semantic = [_semantic_row(f"s{i}.pdf", 0, 0.6 - i / 1000, chunk_id=i) for i in range(1, 61)]
        lexical = [_lexical_row(f"l{i}.pdf", 0, 0.99, chunk_id=100 + i) for i in range(1, 61)]

        scores = _fused(retriever, semantic, lexical, {100 + i: 0.55 for i in range(1, 61)})

        pool = sorted(scores, key=lambda c: -scores[c])[:36]
        assert set(pool) == set(range(1, 19)) | set(range(101, 119))

    def test_equal_lexical_scores_are_ranked_by_chunk_id_as_in_sql(self, retriever):
        scores = _fused(
            retriever,
            [_semantic_row("b.pdf", 0, 0.8, chunk_id=8)],
            [_lexical_row("a.pdf", 0, 0.5, chunk_id=7), _lexical_row("b.pdf", 0, 0.5, chunk_id=8)],
        )

        assert scores == pytest.approx({7: 1 / 61, 8: 1 / 61 + 1 / 62})


class TestSimilarityOfLexicalOnlyChunks:
    def test_the_pipeline_asks_only_for_chunks_vector_search_did_not_return(self, retriever):
        retriever._db = MagicMock()
        retriever._db.documents.search_similar.return_value = [_semantic_row("a.pdf", 0, 0.7, chunk_id=1)]
        retriever._db.documents.search_lexical.return_value = [
            _lexical_row("a.pdf", 0, 0.5, chunk_id=1),
            _lexical_row("b.docx", 2, 0.9, chunk_id=7),
        ]
        retriever._db.documents.similarity_for_chunks.return_value = {7: 0.55}

        filtered = retriever._run_retrieval_pipeline(
            query_clean="query", query_embedding=[0.5] * 768, top_k=5,
            use_hybrid_search=True, scope="ws-1",
        )

        retriever._db.documents.similarity_for_chunks.assert_called_once_with([0.5] * 768, [7], scope="ws-1")
        assert filtered[7]["semantic_score"] == 0.55

    def test_a_failed_similarity_lookup_falls_back_to_semantic_zero(self, retriever):
        retriever._db = MagicMock()
        retriever._db.documents.search_similar.return_value = []
        retriever._db.documents.search_lexical.return_value = [_lexical_row("b.docx", 2, 0.9, chunk_id=7)]
        retriever._db.documents.similarity_for_chunks.side_effect = RuntimeError("pool exhausted")

        filtered = retriever._run_retrieval_pipeline(
            query_clean="query", query_embedding=[0.5] * 768, top_k=5,
            use_hybrid_search=True, scope="ws-1",
        )

        assert filtered[7]["semantic_score"] == 0.0


# ---------------------------------------------------------------------------
# _run_retrieval_pipeline — each arm's own score decides survival: a lexical-only chunk has a
# similarity below the threshold, and must reach the ranking all the same.
# ---------------------------------------------------------------------------

class TestRunRetrievalPipelineThreshold:
    def test_lexical_only_chunk_survives_the_pipeline_filter(self, retriever):
        retriever._db = MagicMock()
        retriever._db.documents.search_similar.return_value = []
        retriever._db.documents.search_lexical.return_value = [
            _lexical_row("only_lexical.pdf", 0, 0.9, chunk_id=1),
        ]
        # Its real similarity is below the threshold: it must survive on lexical_score alone.
        retriever._db.documents.similarity_for_chunks.return_value = {1: 0.10}

        filtered = retriever._run_retrieval_pipeline(
            query_clean="exact identifier",
            query_embedding=[0.0] * 768,
            top_k=5,
            use_hybrid_search=True, scope=ALL_WORKSPACES,
        )

        assert 1 in filtered

    def test_pure_semantic_chunk_not_punished_by_unrelated_lexical_hit(self, retriever):
        retriever._db = MagicMock()
        retriever._db.documents.search_similar.return_value = [
            _semantic_row("semantic_only.pdf", 0, 0.40, chunk_id=2),
        ]
        retriever._db.documents.search_lexical.return_value = [
            _lexical_row("other_chunk.pdf", 0, 0.9, chunk_id=3),
        ]
        retriever._db.documents.similarity_for_chunks.return_value = {3: 0.20}

        filtered = retriever._run_retrieval_pipeline(
            query_clean="query",
            query_embedding=[0.0] * 768,
            top_k=5,
            use_hybrid_search=True, scope=ALL_WORKSPACES,
        )

        assert 2 in filtered

    def test_chunk_below_both_thresholds_is_still_dropped(self, retriever):
        """The fix must not turn the filter into a no-op — a chunk with
        neither a qualifying semantic score nor any lexical match at all
        must still be excluded."""
        retriever._db = MagicMock()
        retriever._db.documents.search_similar.return_value = [
            _semantic_row("weak.pdf", 0, 0.10, chunk_id=4),
        ]
        retriever._db.documents.search_lexical.return_value = []

        filtered = retriever._run_retrieval_pipeline(
            query_clean="query",
            query_embedding=[0.0] * 768,
            top_k=5,
            use_hybrid_search=True, scope=ALL_WORKSPACES,
        )

        assert 4 not in filtered
        assert filtered == {}


# ---------------------------------------------------------------------------
# _deduplicate_results
# ---------------------------------------------------------------------------

class TestDeduplicateResults:
    def test_immediately_adjacent_chunk_is_removed(self, retriever):
        """Chunk at index N+1 in the same file as chunk N must be deduplicated."""
        results = [_result("doc.pdf", 0), _result("doc.pdf", 1)]
        deduped = retriever._deduplicate_results(results)
        assert len(deduped) == 1
        assert deduped[0]["chunk_index"] == 0

    def test_chunks_within_window_of_2_are_removed(self, retriever):
        """Chunks at indices 0, 1, 2 all fall within the deduplication window."""
        results = [_result("doc.pdf", i) for i in range(3)]
        deduped = retriever._deduplicate_results(results)
        assert len(deduped) == 1

    def test_chunks_outside_window_are_kept(self, retriever):
        """Chunk at index 5 is more than 2 positions away from chunk 0 — both kept."""
        results = [_result("doc.pdf", 0), _result("doc.pdf", 5)]
        deduped = retriever._deduplicate_results(results)
        assert len(deduped) == 2

    def test_same_index_different_files_both_kept(self, retriever):
        """Chunk index 0 from two different files are completely independent."""
        results = [_result("a.pdf", 0), _result("b.pdf", 0)]
        deduped = retriever._deduplicate_results(results)
        assert len(deduped) == 2

    def test_empty_input_returns_empty(self, retriever):
        assert retriever._deduplicate_results([]) == []

    def test_single_result_is_passed_through_unchanged(self, retriever):
        results = [_result("doc.pdf", 3)]
        assert retriever._deduplicate_results(results) == results

    def test_interleaved_files_deduplicated_independently(self, retriever):
        """Deduplication state is per-file; chunks from other files don't interfere."""
        results = [
            _result("a.pdf", 0),
            _result("b.pdf", 0),  # same index, different file — kept
            _result("a.pdf", 1),  # adjacent to a.pdf:0 — removed
            _result("b.pdf", 5),  # far from b.pdf:0 — kept
        ]
        deduped = retriever._deduplicate_results(results)
        filenames_and_indices = [(r["filename"], r["chunk_index"]) for r in deduped]

        assert ("a.pdf", 0) in filenames_and_indices
        assert ("b.pdf", 0) in filenames_and_indices
        assert ("a.pdf", 1) not in filenames_and_indices
        assert ("b.pdf", 5) in filenames_and_indices


# ---------------------------------------------------------------------------
# _apply_cross_encoder
# ---------------------------------------------------------------------------

class TestApplyCrossEncoder:
    def test_reranker_reorders_chunks_by_cross_encoder_score(self, retriever):
        """Chunk with low vector-sim but high CE score must rank first after reranking."""
        chunk_b = _result("b.pdf", 0, semantic_score=0.9, text="chunk b text")
        chunk_a = _result("a.pdf", 0, semantic_score=0.3, text="chunk a text")
        # chunk_b starts first (higher combined_score=0.9 vs 0.3)
        deduped = [chunk_b, chunk_a]

        mock_reranker = MagicMock()
        mock_reranker.is_available.return_value = True
        # CE scores in input order: b=0.1 (low), a=0.9 (high)
        # With weight=0.5: b → 0.5*0.9 + 0.5*0.1 = 0.50; a → 0.5*0.3 + 0.5*0.9 = 0.60
        mock_reranker.score.return_value = [0.1, 0.9]

        with patch("src.rag.reranker.get_reranker", return_value=mock_reranker):
            with patch("src.rag.retrieval.config") as cfg:
                cfg.RERANKER_WEIGHT = 0.5
                result = retriever._apply_cross_encoder("test query", deduped)

        assert result[0]["filename"] == "a.pdf"
        assert result[1]["filename"] == "b.pdf"

    def test_order_unchanged_when_reranker_unavailable(self, retriever):
        """When is_available() is False the input order must be preserved."""
        chunk_a = _result("a.pdf", 0, semantic_score=0.9)
        chunk_b = _result("b.pdf", 0, semantic_score=0.3)
        deduped = [chunk_a, chunk_b]

        mock_reranker = MagicMock()
        mock_reranker.is_available.return_value = False

        with patch("src.rag.reranker.get_reranker", return_value=mock_reranker):
            result = retriever._apply_cross_encoder("test query", deduped)

        assert result[0]["filename"] == "a.pdf"
        assert result[1]["filename"] == "b.pdf"

    def test_order_unchanged_when_scores_list_empty(self, retriever):
        """When score() returns [] the if-ce_scores branch is skipped and order is unchanged."""
        chunk_a = _result("a.pdf", 0, semantic_score=0.9)
        chunk_b = _result("b.pdf", 0, semantic_score=0.3)
        deduped = [chunk_a, chunk_b]

        mock_reranker = MagicMock()
        mock_reranker.is_available.return_value = True
        mock_reranker.score.return_value = []

        with patch("src.rag.reranker.get_reranker", return_value=mock_reranker):
            with patch("src.rag.retrieval.config") as cfg:
                cfg.RERANKER_WEIGHT = 0.5
                result = retriever._apply_cross_encoder("test query", deduped)

        assert result[0]["filename"] == "a.pdf"
        assert result[1]["filename"] == "b.pdf"

    def test_combined_score_is_blended_at_configured_weight(self, retriever):
        """combined = (1 - w) * old_combined + w * ce_score."""
        chunk = _result("doc.pdf", 0, semantic_score=0.6, text="some text")
        # combined_score starts at 0.6 (same as semantic_score via _result)

        mock_reranker = MagicMock()
        mock_reranker.is_available.return_value = True
        mock_reranker.score.return_value = [0.4]

        with patch("src.rag.reranker.get_reranker", return_value=mock_reranker):
            with patch("src.rag.retrieval.config") as cfg:
                cfg.RERANKER_WEIGHT = 0.3
                result = retriever._apply_cross_encoder("test query", [chunk])

        expected = 0.7 * 0.6 + 0.3 * 0.4  # 0.54
        assert abs(result[0]["combined_score"] - expected) < 1e-9


# ---------------------------------------------------------------------------
# _rank_and_finalize — the cross-encoder chooses from RERANK_CANDIDATES, not RERANK_TOP_K.
# It scored only the blend's top RERANK_TOP_K, and the blend ranks worse than it does: on the
# P2-3 corpus a pool of 36 put the answer in the context for 67 of 105 questions against 57.
# ---------------------------------------------------------------------------

def _distinct(n: int) -> dict:
    """n candidates in different files, blend-ranked 0 (best) .. n-1, each with distinct words."""
    return _results_dict(*(
        _result(f"doc{i:02d}.pdf", 0, semantic_score=0.9 - i * 0.01, text=f"unique words for passage {i} only{i}")
        for i in range(n)
    ))


def _cross_encoder_preferring(winner: str):
    reranker = MagicMock()
    reranker.is_available.return_value = True
    reranker.score.side_effect = lambda q, passages: [5.0 if winner in p else -1.0 for p in passages]
    return reranker


def _finalize(retriever, candidates: dict, *, reranker_enabled: bool, pool: int, top_k: int = 3):
    with patch("src.rag.retrieval.config") as cfg, \
         patch("src.rag.reranker.get_reranker", return_value=_cross_encoder_preferring("passage 20 ")):
        cfg.ENABLE_DIVERSITY_FILTER = True
        cfg.RERANKER_ENABLED = reranker_enabled
        cfg.RERANKER_WEIGHT = 0.3
        cfg.RERANK_MIN_SCORE = -5.0
        cfg.RERANK_CANDIDATES = pool
        cfg.app_state.get_rag_param.side_effect = {"RERANK_TOP_K": top_k, "DIVERSITY_THRESHOLD": 0.7}.get
        return retriever._rank_and_finalize("query", candidates)


class TestTheCrossEncoderChoosesFromAWiderPool:
    def test_a_candidate_ranked_21st_by_the_blend_reaches_the_context(self, retriever):
        results = _finalize(retriever, _distinct(30), reranker_enabled=True, pool=24)

        assert "doc20.pdf" in {r.filename for r in results}

    def test_only_rerank_top_k_are_kept(self, retriever):
        results = _finalize(retriever, _distinct(30), reranker_enabled=True, pool=24, top_k=3)

        assert len(results) == 3

    def test_a_pool_smaller_than_the_candidate_misses_it(self, retriever):
        # The counterpart: with the old reach the same candidate never meets the cross-encoder.
        results = _finalize(retriever, _distinct(30), reranker_enabled=True, pool=12)

        assert "doc20.pdf" not in {r.filename for r in results}

    def test_without_the_reranker_the_blend_keeps_its_own_top_k(self, retriever):
        results = _finalize(retriever, _distinct(30), reranker_enabled=False, pool=24, top_k=3)

        assert {r.filename for r in results} == {"doc00.pdf", "doc01.pdf", "doc02.pdf"}


# ---------------------------------------------------------------------------
# What reaches the embedder and the lexical search
# ---------------------------------------------------------------------------

@pytest.fixture
def searched():
    """A retriever with a database and an embedder that record what they were asked."""
    from src.rag.cache import embedding_cache

    embedding_cache.clear()  # it outlives a test, and a hit means the embedder is never asked
    ollama, db = MagicMock(), MagicMock()
    ollama.get_embedding_model.return_value = "embedder"
    ollama.generate_embedding.return_value = (True, [0.1] * 768)
    db.documents.search_similar.return_value = []
    db.documents.search_lexical.return_value = []
    return Retriever(db, ollama), ollama, db


def test_a_very_long_query_reaches_the_embedder_whole(searched):
    """1000 words is where `sanitize_query` caps; a shorter cut would go unmentioned."""
    retriever, ollama, _ = searched

    retriever.retrieve_context("word " * 1000, scope=ALL_WORKSPACES)

    assert len(ollama.generate_embedding.call_args[0][1].split()) == 1000


def test_special_characters_are_stripped_before_the_lexical_search(searched):
    retriever, _, db = searched

    retriever.retrieve_context("test <>&\"' query", scope=ALL_WORKSPACES)

    assert db.documents.search_lexical.call_args[0][0] == "test query"


def test_nothing_found_is_an_empty_list(searched):
    assert searched[0].retrieve_context("query", scope=ALL_WORKSPACES) == []


def test_several_workspaces_are_ranked_as_one_search(searched):
    """Ranked apart, the best chunk of a workspace with nothing relevant would tie for first."""
    retriever, _, db = searched
    rows = {
        "ws-1": [_semantic_row("a.pdf", i, 0.9 - i / 100, chunk_id=i + 1, text=f"passage{i}") for i in range(0, 9, 3)],
        "ws-2": [_semantic_row("weak.pdf", 0, 0.4, chunk_id=50)],
    }
    db.documents.search_similar.side_effect = lambda *_, scope, **__: rows[scope]

    with patch("src.rag.retrieval.config.RERANKER_ENABLED", False):
        results = retriever.retrieve_context("query", scope="ws-1", additional_workspace_ids=["ws-2"])

    scores = {r.chunk_id: r.metadata["combined_score"] for r in results}
    assert scores == pytest.approx({1: 1 / 61, 4: 1 / 62, 7: 1 / 63, 50: 1 / 64})
