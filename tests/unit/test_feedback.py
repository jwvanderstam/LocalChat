"""
Tests for src/db/feedback.py and src/routes/feedback_routes.py

Covers:
  - FeedbackRepository.feedback.insert: valid ratings, invalid rating, DB unavailable
  - FeedbackRepository.feedback.count_retrieved/positive/negative: upsert calls
  - FeedbackRepository.feedback.stats: aggregate shape, unavailable DB
  - FeedbackRepository.feedback.stale_chunks: DB unavailable returns []
  - FeedbackRepository.feedback.trend: DB unavailable returns []
  - FeedbackRepository.feedback.export_pairs: DB unavailable returns []
  - feedback_routes POST /api/feedback: valid, invalid rating, missing DB
  - feedback_routes GET /api/feedback/stats: success, DB unavailable
  - feedback_pipeline: export, write_jsonl, _ndcg_at_k
"""

import json
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.db.workspace_keys import generate_api_key
from tests.utils.auth import admin_headers, authorise_db

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _Host:
    """The connection a repository runs over, holding it as ``Database`` does."""


def _host(repository, attr):
    """A host with *repository* attached as *attr*, as ``Database.__init__`` does."""
    host = _Host()
    setattr(host, attr, repository(host))
    return host


def _make_db(connected=True):
    db = MagicMock()
    db.is_connected = connected
    return db


def _make_app(db=None, db_ok=True):
    app = MagicMock()
    app.db = db or _make_db(connected=db_ok)
    app.startup_status = {"database": db_ok}
    return app


# ===========================================================================
# FeedbackRepository — insert_feedback
# ===========================================================================

class TestInsertFeedback:
    def _mixin(self, connected=True):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = connected
        ctx = MagicMock()
        ctx.__enter__ = MagicMock(return_value=MagicMock())
        ctx.__exit__ = MagicMock(return_value=False)
        m.get_connection = MagicMock(return_value=ctx)
        return m

    def test_raises_when_db_unavailable(self):
        from src.db.connection import DatabaseUnavailableError
        m = self._mixin(connected=False)
        with pytest.raises(DatabaseUnavailableError):
            m.feedback.insert(1)

    def test_raises_on_invalid_rating(self):
        m = self._mixin()
        with pytest.raises(ValueError, match="rating must be"):
            m.feedback.insert(0)

    def test_raises_on_invalid_rating_positive(self):
        m = self._mixin()
        with pytest.raises(ValueError):
            m.feedback.insert(2)

    def test_returns_uuid_string(self):
        m = self._mixin()
        result = m.feedback.insert(1, message_id=42, conversation_id="conv-1")
        assert isinstance(result, str)
        uuid.UUID(result)  # must be valid UUID

    def test_thumbs_down_accepted(self):
        m = self._mixin()
        result = m.feedback.insert(-1)
        assert isinstance(result, str)


# ===========================================================================
# FeedbackRepository — chunk stats
# ===========================================================================

class TestChunkStats:
    def _mixin(self, connected=True):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = connected
        ctx = MagicMock()
        ctx.__enter__ = MagicMock(return_value=MagicMock())
        ctx.__exit__ = MagicMock(return_value=False)
        m.get_connection = MagicMock(return_value=ctx)
        return m

    def test_increment_retrieved_no_op_when_disconnected(self):
        m = self._mixin(connected=False)
        m.feedback.count_retrieved([1, 2])
        m.get_connection.assert_not_called()

    def test_increment_retrieved_no_op_on_empty_list(self):
        m = self._mixin()
        m.feedback.count_retrieved([])
        m.get_connection.assert_not_called()

    def test_increment_retrieved_calls_connection(self):
        m = self._mixin()
        m.feedback.count_retrieved([10, 11])
        m.get_connection.assert_called_once()

    def test_increment_positive_no_op_when_disconnected(self):
        m = self._mixin(connected=False)
        m.feedback.count_positive([5])
        m.get_connection.assert_not_called()

    def test_increment_negative_no_op_when_disconnected(self):
        m = self._mixin(connected=False)
        m.feedback.count_negative([5])
        m.get_connection.assert_not_called()


# ===========================================================================
# FeedbackRepository — read operations
# ===========================================================================

class TestFeedbackReadOps:
    def _mixin_with_result(self, query_result, connected=True):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = connected

        cur = MagicMock()
        cur.fetchone.return_value = query_result[0] if query_result else (0, 0, 0)
        cur.fetchall.return_value = query_result
        cur.description = [("col",)]
        cur.__enter__ = MagicMock(return_value=cur)
        cur.__exit__ = MagicMock(return_value=False)

        conn = MagicMock()
        conn.cursor.return_value = cur
        conn.__enter__ = MagicMock(return_value=conn)
        conn.__exit__ = MagicMock(return_value=False)

        m.get_connection = MagicMock(return_value=conn)
        return m

    def test_get_feedback_stats_returns_zero_dict_when_disconnected(self):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = False
        stats = m.feedback.stats()
        assert stats["total"] == 0
        assert stats["thumbs_up_rate"] is None

    def test_get_stale_chunks_returns_empty_when_disconnected(self):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = False
        assert m.feedback.stale_chunks() == []

    def test_get_feedback_trend_returns_empty_when_disconnected(self):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = False
        assert m.feedback.trend() == []

    def test_export_feedback_pairs_returns_empty_when_disconnected(self):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = False
        assert m.feedback.export_pairs() == []


# ---------------------------------------------------------------------------
# Route test helpers — minimal FastAPI app per the testing standard
# ---------------------------------------------------------------------------

def _make_fastapi_app(db_ok=True, insert_raises=False, stats=None, trend=None, stale=None):
    """Minimal FastAPI app wired for feedback route tests."""
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from src.routes_fastapi.feedback_routes import router
    from tests.utils.app import route_app

    test_app = route_app()
    test_app.include_router(router, prefix="/api")

    mock_db = MagicMock()
    mock_db.is_connected = db_ok
    mock_db.documents.citable_chunk_ids.side_effect = lambda ids, scope, global_tier: set(ids)
    if insert_raises:
        mock_db.feedback.insert.side_effect = Exception("DB error")
    else:
        mock_db.feedback.insert.return_value = str(uuid.uuid4())
    mock_db.feedback.stats.return_value = stats or {
        "total": 0, "positive": 0, "negative": 0, "thumbs_up_rate": None, "by_type": {}
    }
    mock_db.feedback.trend.return_value = trend or []
    mock_db.feedback.stale_chunks.return_value = stale or []

    test_app.state.db = authorise_db(mock_db, role="admin")
    test_app.state.startup_status = {"database": db_ok}
    # Route-behaviour tests, not authorisation tests — so they sign in as a real
    # viewer rather than switching the guard off.
    client = TestClient(test_app, raise_server_exceptions=False)
    client.headers.update(admin_headers())
    return test_app, client


# ===========================================================================
# POST /api/feedback
# ===========================================================================

class TestFeedbackRoute:
    def test_valid_thumbs_up_returns_201(self):
        _, client = _make_fastapi_app()
        resp = client.post("/api/feedback", json={"rating": 1, "message_id": 42})
        assert resp.status_code == 201
        data = resp.json()
        assert data["ok"] is True
        assert "id" in data

    def test_valid_thumbs_down_returns_201(self):
        _, client = _make_fastapi_app()
        resp = client.post("/api/feedback", json={"rating": -1})
        assert resp.status_code == 201

    def test_invalid_rating_returns_400(self):
        _, client = _make_fastapi_app()
        resp = client.post("/api/feedback", json={"rating": 0})
        assert resp.status_code == 400

    def test_db_unavailable_returns_503(self):
        _, client = _make_fastapi_app(db_ok=False)
        resp = client.post("/api/feedback", json={"rating": 1})
        assert resp.status_code == 503

    def test_db_exception_returns_500(self):
        _, client = _make_fastapi_app(insert_raises=True)
        resp = client.post("/api/feedback", json={"rating": 1})
        assert resp.status_code == 500

    def test_positive_increments_chunk_positive(self):
        app, client = _make_fastapi_app()
        payload = {"rating": 1, "message_id": 1, "source_chunk_ids": [10, 11]}
        client.post("/api/feedback", json=payload)
        app.state.db.feedback.count_positive.assert_called_once_with([10, 11])

    def test_negative_increments_chunk_negative(self):
        app, client = _make_fastapi_app()
        payload = {"rating": -1, "message_id": 1, "source_chunk_ids": [5]}
        client.post("/api/feedback", json=payload)
        app.state.db.feedback.count_negative.assert_called_once_with([5])

    def test_a_chunk_outside_the_scope_is_404_and_records_nothing(self):
        app, client = _make_fastapi_app()
        app.state.db.documents.citable_chunk_ids.side_effect = None
        app.state.db.documents.citable_chunk_ids.return_value = set()
        resp = client.post("/api/feedback", json={"rating": 1, "source_chunk_ids": [5]})
        assert resp.status_code == 404
        app.state.db.feedback.insert.assert_not_called()

    def test_a_signed_in_user_may_rate_a_global_chunk(self):
        app, client = _make_fastapi_app()
        client.post("/api/feedback", json={"rating": 1, "source_chunk_ids": [5]})
        assert app.state.db.documents.citable_chunk_ids.call_args.kwargs["global_tier"] is True

    def test_a_workspace_api_key_may_not_rate_a_global_chunk(self):
        app, client = _make_fastapi_app()
        app.state.db.api_keys.resolve.return_value = ("ws-1", "editor")
        key, _, _ = generate_api_key()
        client.headers.clear()
        client.post("/api/feedback", json={"rating": 1, "source_chunk_ids": [5]},
                    headers={"Authorization": f"Bearer {key}"})
        assert app.state.db.documents.citable_chunk_ids.call_args.kwargs["global_tier"] is False

    def test_no_chunk_ids_no_stat_update(self):
        app, client = _make_fastapi_app()
        client.post("/api/feedback", json={"rating": 1})
        app.state.db.feedback.count_positive.assert_not_called()


# ===========================================================================
# GET /api/feedback/stats
# ===========================================================================

class TestFeedbackBodyIsTyped:
    """Each id is looked up in Postgres; one of the wrong type reached it and answered 500."""

    @pytest.mark.parametrize("body", [
        {"rating": 1, "conversation_id": "not-a-uuid"},
        {"rating": 1, "conversation_id": "urn:uuid:00000000-0000-4000-8000-000000000001"},
        {"rating": 1, "message_id": "42"},
        {"rating": 1, "source_chunk_ids": [10, "x"]},
        {"rating": 1, "correct_doc_ids": "doc.pdf"},
    ])
    def test_a_malformed_id_is_a_400_and_nothing_is_looked_up(self, body):
        app, client = _make_fastapi_app()
        resp = client.post("/api/feedback", json=body)
        field = next(k for k in body if k != "rating")
        assert (resp.status_code, resp.json()["message"].split(":")[0], app.state.db.conversations.method_calls,
                app.state.db.feedback.insert.called) == (400, field, [], False)

    def test_well_formed_ids_reach_the_insert(self):
        """The control: a model refusing every body would pass the test above."""
        app, client = _make_fastapi_app()
        conversation = "00000000-0000-4000-8000-000000000001"
        resp = client.post("/api/feedback", json={
            "rating": -1, "message_id": 7, "conversation_id": conversation,
            "correct_doc_ids": ["a.pdf"], "source_chunk_ids": [10, 11],
        })
        assert resp.status_code == 201
        app.state.db.feedback.insert.assert_called_once_with(
            -1, message_id=7, conversation_id=conversation,
            feedback_type="answer_quality", correct_doc_ids=["a.pdf"],
        )


class TestFeedbackStatsRoute:
    def test_returns_200_with_stats_structure(self):
        _, client = _make_fastapi_app(
            stats={"total": 10, "positive": 7, "negative": 3, "thumbs_up_rate": 0.7, "by_type": {}}
        )
        resp = client.get("/api/feedback/stats")
        assert resp.status_code == 200
        data = resp.json()
        assert "stats" in data
        assert "trend" in data
        assert "stale_chunks" in data
        assert "period_days" in data

    def test_db_unavailable_returns_503(self):
        _, client = _make_fastapi_app(db_ok=False)
        resp = client.get("/api/feedback/stats")
        assert resp.status_code == 503


# ===========================================================================
# feedback_pipeline helpers
# ===========================================================================

class TestFeedbackPipeline:
    def test_ndcg_at_k_perfect_ranking(self):
        from src.rag.feedback_pipeline import _ndcg_at_k
        assert _ndcg_at_k([1, 1, 0, 0]) == pytest.approx(1.0)

    def test_ndcg_at_k_no_relevant(self):
        from src.rag.feedback_pipeline import _ndcg_at_k
        assert _ndcg_at_k([0, 0, 0]) == 0.0

    def test_ndcg_at_k_worst_ranking(self):
        from src.rag.feedback_pipeline import _ndcg_at_k
        # Relevant items at the end → lower score than perfect
        assert _ndcg_at_k([0, 0, 1, 1]) < 1.0

    def test_export_training_pairs_calls_db(self):
        from src.rag.feedback_pipeline import export_training_pairs
        db = MagicMock()
        db.feedback.export_pairs.return_value = [{"query": "q", "chunk_text": "c", "label": 1}]
        pairs = export_training_pairs(db, days=3)
        db.feedback.export_pairs.assert_called_once_with(days=3)
        assert len(pairs) == 1

    def test_finetune_reranker_builds_eval_pairs_from_input_examples(self, tmp_path):
        """Exercises the real sentence-transformers InputExample construction and the
        post-fine-tune eval_pairs loop, mocking only the (slow) model fit/predict calls."""
        from src.rag.feedback_pipeline import finetune_reranker

        pairs = [
            {"query": f"q{i}", "chunk_text": f"c{i}", "label": i % 2}
            for i in range(10)
        ]

        mock_model = MagicMock()
        mock_model.predict.return_value = [0.9, 0.1]
        with patch("sentence_transformers.CrossEncoder", return_value=mock_model):
            result = finetune_reranker(pairs, output_dir=str(tmp_path))

        assert result["pair_count"] == 10
        mock_model.fit.assert_called_once()
        mock_model.predict.assert_called_once()
        # eval_pairs must be (query, chunk_text) tuples pulled from the real InputExample.texts
        called_eval_pairs = mock_model.predict.call_args[0][0]
        assert all(isinstance(p, tuple) and len(p) == 2 for p in called_eval_pairs)

    def test_finetune_reranker_writes_beside_the_model_the_reranker_loads(self, tmp_path):
        """R-11: in the image only /app/data is writable, so the default follows RERANKER_MODEL_PATH."""
        from src import config
        from src.rag.feedback_pipeline import finetune_reranker

        pairs = [{"query": f"q{i}", "chunk_text": f"c{i}", "label": i % 2} for i in range(10)]
        mock_model = MagicMock()
        mock_model.predict.return_value = [0.9, 0.1]
        with patch.object(config, "RERANKER_MODEL_PATH", str(tmp_path / "reranker" / "latest")), \
                patch("sentence_transformers.CrossEncoder", return_value=mock_model):
            result = finetune_reranker(pairs)

        written = Path(result["output_path"])
        assert (written.parent, (tmp_path / "reranker" / "latest.txt").read_text(encoding="utf-8")) == (
            tmp_path / "reranker", str(written))

    def test_write_jsonl_creates_file(self, tmp_path):
        from src.rag.feedback_pipeline import write_jsonl
        pairs = [{"query": "q1", "chunk_text": "c1", "label": 1}]
        out = tmp_path / "pairs.jsonl"
        write_jsonl(pairs, out)
        lines = out.read_text().strip().split("\n")
        assert len(lines) == 1
        assert json.loads(lines[0]) == pairs[0]

    def test_run_exports_and_returns_count(self):
        from src.rag.feedback_pipeline import run
        db = MagicMock()
        db.feedback.export_pairs.return_value = [
            {"query": "q", "chunk_text": "c", "label": 1}
        ] * 5
        result = run(db, days=7)
        assert result["pairs_exported"] == 5
        assert result["days"] == 7

# ===========================================================================
# FeedbackRepository.feedback.insert_reranker_version
# ===========================================================================

class TestInsertRerankerVersion:
    """Returns the new id, or None on error — that is the documented contract.

    The line under test replaced `assert row is not None`: an assertion inside
    `try: ... except Exception:`, which the except swallowed and which `python -O`
    removes outright (SonarCloud S5779). Nothing covered it either way.
    """

    def _mixin(self, fetchone, connected=True):
        from src.db.feedback import FeedbackRepository
        m = _host(FeedbackRepository, "feedback")
        m.is_connected = connected

        cur = MagicMock()
        cur.fetchone.return_value = fetchone
        cur.__enter__ = MagicMock(return_value=cur)
        cur.__exit__ = MagicMock(return_value=False)

        conn = MagicMock()
        conn.cursor.return_value = cur
        conn.__enter__ = MagicMock(return_value=conn)
        conn.__exit__ = MagicMock(return_value=False)

        m.get_connection = MagicMock(return_value=conn)
        return m

    def test_the_new_id_is_returned_as_a_string(self):
        m = self._mixin(fetchone=(uuid.UUID(int=7),))
        assert m.feedback.insert_reranker_version({"pair_count": 5}) == str(uuid.UUID(int=7))

    def test_an_insert_that_returns_no_row_yields_none(self):
        """The case the deleted assert stood in for. It must be the documented
        None, not an AssertionError logged as a warning."""
        m = self._mixin(fetchone=None)
        assert m.feedback.insert_reranker_version({"pair_count": 5}) is None

    def test_a_disconnected_database_yields_none(self):
        m = self._mixin(fetchone=None, connected=False)
        assert m.feedback.insert_reranker_version({"pair_count": 5}) is None
