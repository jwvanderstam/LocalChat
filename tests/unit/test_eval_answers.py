"""P2-3 — the parts of the answer evaluation that decide its numbers.

The model calls cannot run here; what can is everything that turns their output into a
score, and each of these would bias the baseline silently if it were wrong.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

# `scripts/` is not a package, so the script is loaded by path.
_SPEC = importlib.util.spec_from_file_location(
    "eval_answers", Path(__file__).resolve().parents[2] / "scripts" / "eval_answers.py"
)
ev = importlib.util.module_from_spec(_SPEC)
sys.modules["eval_answers"] = ev
_SPEC.loader.exec_module(ev)


def _result(rank, proof=True, correct=1.0, faithful=1.0):
    return {"rank": rank, "proof_in_context": proof, "correct": correct, "faithful": faithful}


class TestProofMatching:
    def test_whitespace_and_case_do_not_break_a_verbatim_quote(self):
        passage = "The contract term is\n  five (5) YEARS from signature."
        assert ev.normalise("contract term is five (5) years") in ev.normalise(passage)

    def test_a_paraphrase_is_not_a_quote(self):
        assert ev.normalise("the term lasts five years") not in ev.normalise(
            "The contract term is five (5) years from signature."
        )


class TestJsonFromAModelReply:
    def test_json_wrapped_in_prose_is_extracted(self):
        raw = 'Sure! Here it is:\n{"question": "Q?", "answer": "A", "quote": "q"}\nHope that helps.'
        assert ev.parse_json_object(raw) == {"question": "Q?", "answer": "A", "quote": "q"}

    def test_a_brace_inside_a_string_does_not_end_the_object_early(self):
        raw = '{"reason": "uses {braces}", "correct": "yes"}'
        assert ev.parse_json_object(raw) == {"reason": "uses {braces}", "correct": "yes"}

    def test_no_object_is_none_not_an_exception(self):
        assert ev.parse_json_object("I cannot answer that.") is None


class TestRelevanceRank:
    def test_documents_rank_by_their_best_chunk_not_their_position(self):
        """Retrieval returns documents alphabetically; ranking by position measured the alphabet."""
        scored = [("a.pdf", 0.2), ("a.pdf", 0.3), ("b.docx", 0.9), ("c.pptx", 0.5)]
        assert ev.relevance_rank("folder/b.docx", scored) == 1
        assert ev.relevance_rank("a.pdf", scored) == 3

    def test_several_chunks_of_one_document_are_one_rank(self):
        scored = [("a.pdf", 0.9), ("a.pdf", 0.8), ("a.pdf", 0.7), ("b.docx", 0.6)]
        assert ev.relevance_rank("b.docx", scored) == 2

    def test_a_missing_source_has_no_rank(self):
        assert ev.relevance_rank("c.pptx", [("a.pdf", 1.0)]) is None


class TestPinnedRetrievalSettings:
    def test_persisted_overrides_are_ignored_and_the_file_is_untouched(self, tmp_path):
        """A maintainer's app_state.json decided the first baseline's retrieval settings."""
        import types

        state_file = tmp_path / "app_state.json"
        state_file.write_text('{"rag_params": {"TOP_K_RESULTS": 40}}')

        class _State:
            def __init__(self):
                self.state = {"rag_params": {"TOP_K_RESULTS": 40}}

            def get_rag_param(self, key):
                return self.state.get("rag_params", {}).get(key, {"TOP_K_RESULTS": 30}.get(key, 1))

        cfg = types.SimpleNamespace(
            app_state=_State(), RERANKER_ENABLED=True, RERANKER_WEIGHT=0.3, RERANK_CANDIDATES=36,
            CHUNK_SIZE=1200, CHUNK_OVERLAP=150, MAX_CONTEXT_LENGTH=24576,
        )
        settings = ev.pin_retrieval_settings(cfg)
        assert settings["TOP_K_RESULTS"] == 30
        assert state_file.read_text() == '{"rag_params": {"TOP_K_RESULTS": 40}}'

    def test_different_retrieval_settings_are_not_comparable(self):
        base = {"answer_model": "m", "judge_model": "j", "judge_prompt": "v1", "retrieval": {"TOP_K_RESULTS": 30}}
        run = {**base, "retrieval": {"TOP_K_RESULTS": 40}}
        assert [m.split()[0] for m in ev.instrument_mismatch(run, base)] == ["retrieval"]


class TestSummary:
    def test_metrics_combine_every_case(self):
        """Two cases with different outcomes, so a metric that kept only the last would show."""
        summary = ev.summarise([_result(1, True, 1.0, 1.0), _result(4, False, 0.5, 0.0)])
        assert summary["source_recall@1"] == 0.5
        assert summary["source_recall@5"] == 1.0
        assert summary["source_mrr"] == round((1 + 1 / 4) / 2, 3)
        assert summary["proof_recall"] == 0.5
        assert summary["answer_correct"] == 0.75
        assert summary["faithfulness"] == 0.5

    def test_an_unparseable_verdict_is_left_out_not_scored_zero(self):
        summary = ev.summarise([_result(1, correct=None, faithful=None), _result(1, correct=1.0)])
        assert summary["answer_correct"] == 1.0


class TestRegressionCheck:
    BASELINE = {"tolerance": 0.05, "metrics": {"answer_correct": 0.80, "source_mrr": 0.60}}

    def test_a_drop_within_tolerance_passes(self):
        assert ev.regressions({"answer_correct": 0.76, "source_mrr": 0.60}, self.BASELINE) == []

    def test_a_drop_beyond_tolerance_is_named(self):
        failed = ev.regressions({"answer_correct": 0.74, "source_mrr": 0.60}, self.BASELINE)
        assert [line.split(":")[0] for line in failed] == ["answer_correct"]


class TestJudgeAgreement:
    def test_exact_and_within_one(self):
        pairs = [("yes", "yes"), ("partial", "yes"), ("no", "yes"), ("no", "no")]
        assert ev.agreement(pairs) == {"n": 4, "exact": 0.5, "within_one": 0.75}

    def test_unscored_rows_are_skipped(self):
        assert ev.agreement([("", "yes"), ("yes", "yes")])["n"] == 1


class TestPrivacyGuard:
    def test_an_output_inside_the_repository_is_refused(self):
        with pytest.raises(SystemExit, match="inside the repository"):
            ev.refuse_inside_repo(ev.REPO_ROOT / "tests" / "eval" / "cases.yaml")

    def test_an_output_outside_it_is_allowed(self, tmp_path):
        ev.refuse_inside_repo(tmp_path / "cases.yaml")


class TestJudgePrompts:
    @pytest.mark.parametrize("version", ["v1", "v2", "v3"])
    def test_every_prompt_formats_and_carries_the_answer(self, version):
        """A stray brace in a template is a KeyError halfway through a run, not at import."""
        text = ev.JUDGE_PROMPTS[version].format(
            question="Q?", reference="R.", context="C.", answer="ANSWER-MARKER"
        )
        assert "ANSWER-MARKER" in text
        assert "{" in text  # the JSON example survives formatting

    def test_v2_has_every_specific_checked(self):
        """The failure v1 passed: a correct core with an invented clause or section number."""
        assert "clause, section and page numbers" in ev.JUDGE_PROMPTS["v2"]
        assert "clause" not in ev.JUDGE_PROMPTS["v1"]


class TestJudgeV3:
    RESULT = {"question": "Q?", "reference_answer": "R.", "context": "CONTEXT-MARKER", "answer": "A."}

    def _judge(self, monkeypatch, prompt, replies):
        sent = []

        def fake_ask(model, text):
            sent.append(text)
            return replies[len(sent) - 1]

        monkeypatch.setattr(ev, "ask_json", fake_ask)
        return ev.judge(self.RESULT, "m", prompt), sent

    def test_correct_comes_from_a_call_that_never_sees_the_context(self, monkeypatch):
        """Given the whole context, the judge graded verbatim-correct answers partial; it agreed
        with the blind grades on only 28 of 104."""
        verdict, sent = self._judge(monkeypatch, "v3", [
            {"correct": "partial", "faithful": "no"}, {"correct": "yes"},
        ])
        assert (verdict["correct"], verdict["faithful"]) == (1.0, 0.0)
        assert "CONTEXT-MARKER" in sent[0]
        assert "CONTEXT-MARKER" not in sent[1]

    def test_v2_still_grades_both_in_one_call(self, monkeypatch):
        verdict, sent = self._judge(monkeypatch, "v2", [{"correct": "partial", "faithful": "no"}])
        assert (verdict["correct"], verdict["faithful"], len(sent)) == (0.5, 0.0, 1)

    def test_an_unparseable_correct_call_is_unscored_not_borrowed_from_v2(self, monkeypatch):
        verdict, _ = self._judge(monkeypatch, "v3", [{"correct": "yes", "faithful": "yes"}, None])
        assert verdict["correct"] is None


class TestJudgeWindow:
    def test_the_judge_call_asks_for_twice_the_answer_models_window(self, monkeypatch):
        """At Ollama's default window the context the answer model saw is cut before the judge
        reads it, so an answer drawing on a later passage is graded unfaithful."""
        from src import config

        posted = {}

        class Reply:
            def raise_for_status(self):
                pass

            def json(self):
                return {"message": {"content": '{"faithful": "yes"}'}}

        def fake_post(url, json, timeout):
            posted.update(json)
            return Reply()

        monkeypatch.setattr("httpx.post", fake_post)
        ev.ask_json("m", "prompt")
        assert posted["options"] == {"temperature": 0, "num_ctx": 2 * config.OLLAMA_NUM_CTX}


class TestAnswerRetry:
    TIMEOUT = RuntimeError("Ollama did not respond within 120 s (model: m).")

    def _answer(self, outcomes):
        import asyncio

        calls = []

        class Client:
            async def generate_chat_completion(self, model, messages):
                calls.append(model)
                outcome = outcomes[len(calls) - 1]
                if isinstance(outcome, Exception):
                    raise outcome
                return {"message": {"content": outcome}}

        loop = asyncio.new_event_loop()
        try:
            return ev.answer_once_more_on_timeout(loop, Client(), "m", []), calls
        finally:
            loop.close()

    def test_a_timeout_is_asked_again_and_the_second_reply_kept(self):
        assert self._answer([self.TIMEOUT, "the answer"]) == ("the answer", ["m", "m"])

    def test_a_second_timeout_still_ends_the_run(self):
        with pytest.raises(RuntimeError, match="did not respond"):
            self._answer([self.TIMEOUT, self.TIMEOUT])

    def test_another_error_is_not_asked_again(self):
        with pytest.raises(RuntimeError, match="model not found"):
            self._answer([RuntimeError("model not found"), "never reached"])


class TestOneCaseFailing:
    CASES = [{"id": 1}, {"id": 2}, {"id": 3}]

    @staticmethod
    def _measure(seen, broken=()):
        def measure(case):
            seen.append(case["id"])
            if case["id"] in broken:
                raise RuntimeError("Ollama did not respond within 120 s")
            return {"id": case["id"], "answer": f"a{case['id']}"}
        return measure

    def test_a_failed_case_is_recorded_and_the_cases_after_it_still_run(self, tmp_path):
        results, failed = ev.run_cases(self.CASES, self._measure([], broken={2}), tmp_path / "c.jsonl", False)
        assert ([r["id"] for r in results], failed) == (
            [1, 3], [{"id": 2, "error": "RuntimeError: Ollama did not respond within 120 s"}]
        )

    def test_resume_measures_only_what_the_checkpoint_lacks(self, tmp_path):
        checkpoint = tmp_path / "c.jsonl"
        ev.run_cases(self.CASES, self._measure([], broken={2}), checkpoint, False)
        seen = []
        results, failed = ev.run_cases(self.CASES, self._measure(seen), checkpoint, True)
        assert (seen, [r["answer"] for r in results], failed) == ([2], ["a1", "a2", "a3"], [])

    def test_a_fresh_run_discards_an_old_checkpoint(self, tmp_path):
        checkpoint = tmp_path / "c.jsonl"
        checkpoint.write_text('{"id": 1, "answer": "stale"}\n', encoding="utf-8")
        seen = []
        ev.run_cases(self.CASES, self._measure(seen), checkpoint, False)
        assert seen == [1, 2, 3]

    def test_a_line_cut_off_mid_write_is_measured_again(self, tmp_path):
        checkpoint = tmp_path / "c.jsonl"
        checkpoint.write_text('{"id": 1, "answer": "a1"}\n{"id": 2, "ans', encoding="utf-8")
        assert list(ev.read_checkpoint(checkpoint)) == [1]

    def test_a_run_with_failed_cases_is_not_comparable_with_the_baseline(self):
        assert ev.instrument_mismatch({"failed": [{"id": 2, "error": "x"}]}, {}) == [
            "failed [{'id': 2, 'error': 'x'}] vs baseline None"
        ]


class TestSelectForRejudge:
    RESULTS = [
        {"id": 1, "question": "What is the term?", "reference_answer": "old"},
        {"id": 2, "question": "Who signs?", "reference_answer": "x"},
        {"id": 3, "question": "When does it end?", "reference_answer": "y"},
        {"id": 4, "question": "Orphan?", "reference_answer": "z"},
    ]
    CASES = [
        {"id": 1, "status": "accepted", "question": "What is  the TERM?", "reference_answer": "fixed"},
        {"id": 2, "status": "rejected", "question": "Who signs?", "reference_answer": "x"},
        {"id": 3, "status": "accepted", "question": "When does the contract end?", "reference_answer": "y"},
    ]

    def test_each_result_lands_in_exactly_one_bucket(self):
        keep, dropped, stale = ev.select_for_rejudge(self.RESULTS, self.CASES)
        assert [r["id"] for r in keep] == [1]
        assert dropped == [2, 4]
        assert stale == [3]

    def test_an_edited_reference_answer_is_the_one_graded_against(self):
        keep, _, _ = ev.select_for_rejudge(self.RESULTS, self.CASES)
        assert keep[0]["reference_answer"] == "fixed"


class TestUnusablePassages:
    def test_a_table_of_contents_is_skipped(self):
        toc = "\n".join([
            "1 Introduction .......... 3",
            "2 Service description .......... 5",
            "2.1 Service levels .......... 7",
            "3 Pricing .......... 12",
        ])
        assert ev.looks_unusable(toc)

    def test_a_fill_in_template_is_skipped(self):
        assert ev.looks_unusable("Solution overview. Please describe the desired solution for each site.")

    def test_ordinary_prose_with_numbers_is_kept(self):
        """Contract text is full of numbers; only a list of titles ending in page numbers is a TOC."""
        prose = (
            "The Supplier shall restore service within 4 hours for Priority 1 incidents.\n"
            "Availability is measured monthly and must reach 99.95 percent.\n"
            "Service credits of 5 percent apply for each 0.1 percent below target.\n"
            "Credits are capped at 20 percent of the monthly charge."
        )
        assert not ev.looks_unusable(prose)


class TestCalibrationScoring:
    def test_rejected_and_rereferenced_cases_are_handled_and_the_grader_is_named(self, tmp_path, capsys):
        import json
        import types

        results = tmp_path / "results.json"
        results.write_text(json.dumps({"results": [
            {"id": 1, "reference_answer": "same", "correct": 1.0, "faithful": 1.0},
            {"id": 2, "reference_answer": "fixed since", "correct": 0.0, "faithful": 0.5},
        ]}))
        sheet = tmp_path / "sheet.json"
        sheet.write_text(json.dumps({"cases": [
            {"id": 1, "reference_answer": "same", "human_correct": "yes", "human_faithful": "yes", "grader": "claude"},
            {"id": 2, "reference_answer": "old", "human_correct": "yes", "human_faithful": "partial", "grader": "claude"},
            {"id": 3, "reference_answer": "x", "human_correct": "no", "human_faithful": "no", "grader": "claude"},
        ]}))
        ev.cmd_calibrate(types.SimpleNamespace(results=results, score=sheet))
        out = json.loads(capsys.readouterr().out)
        assert out["graders"] == ["claude"]
        assert out["missing_results"] == [3]
        assert out["correct"]["n"] == 1   # case 2's reference changed after it was graded
        assert out["faithful"] == {"n": 2, "exact": 1.0, "within_one": 1.0, "judge_bias": 0.0}


class TestInstrumentMismatch:
    BASELINE = {"answer_model": "llama3.2", "judge_model": "mistral", "judge_prompt": "v1"}

    def test_the_same_instrument_is_comparable(self):
        assert ev.instrument_mismatch(dict(self.BASELINE), self.BASELINE) == []

    def test_a_different_judge_prompt_is_not_a_regression_to_report(self):
        """A stricter judge lowers the scores without the chat changing at all."""
        run = {**self.BASELINE, "judge_prompt": "v2"}
        assert [m.split()[0] for m in ev.instrument_mismatch(run, self.BASELINE)] == ["judge_prompt"]


class TestJudgeBias:
    def test_a_lenient_judge_has_a_positive_bias(self):
        """Agreement alone hides which way the misses lean; this is what says a metric is overstated."""
        pairs = [("no", "yes"), ("partial", "yes"), ("yes", "yes"), ("no", "no")]
        assert ev.mean_bias(pairs) == round(3 / 4 - 1.5 / 4, 3)

    def test_nothing_graded_is_none_not_zero(self):
        assert ev.mean_bias([("", "yes")]) is None


class TestQuickCalibrationSheet:
    def test_a_correct_only_sheet_carries_no_context_and_scores_only_correct(self, tmp_path, capsys):
        import json
        import types

        results = tmp_path / "results.json"
        results.write_text(json.dumps({"results": [
            {"id": i, "question": f"q{i}", "reference_answer": "r", "answer": "a",
             "context": "C" * 5000, "correct": 1.0, "faithful": 1.0} for i in range(1, 4)
        ]}))
        sheet = tmp_path / "quick.json"
        cases = tmp_path / "cases.json"
        cases.write_text(json.dumps({"cases": [
            {"id": i, "source": f"s{i}", "proof": f"p{i}", "passage": f"t{i}"} for i in range(1, 4)]}))
        ev.cmd_calibrate(types.SimpleNamespace(
            results=results, score=None, out=sheet, cases=cases, n=3, seed=7, dims="correct"))
        made = json.loads(sheet.read_text())
        assert made["dims"] == ["correct"]
        assert all("context" not in c and "human_faithful" not in c for c in made["cases"])
        # A grader sees what each reference rests on, and never the judge's verdict.
        assert {(c["id"], c["source"], c["proof"], c["passage"]) for c in made["cases"]} == {
            (i, f"s{i}", f"p{i}", f"t{i}") for i in range(1, 4)}
        assert all("correct" not in c and "faithful" not in c for c in made["cases"])

        for c in made["cases"]:
            c["human_correct"] = "partial"
        sheet.write_text(json.dumps(made))
        capsys.readouterr()
        ev.cmd_calibrate(types.SimpleNamespace(results=results, score=sheet))
        out = json.loads(capsys.readouterr().out)
        assert set(out) == {"graders", "missing_results", "reference_wrong", "correct"}
        assert out["correct"]["judge_bias"] == 0.5

    def test_a_flagged_reference_counts_only_once_it_has_been_corrected(self, tmp_path, capsys):
        import json
        import types

        results = tmp_path / "results.json"
        results.write_text(json.dumps({"results": [
            {"id": 1, "reference_answer": "r", "correct": 1.0},
            {"id": 2, "reference_answer": "r", "correct": 0.0},
            {"id": 3, "reference_answer": "corrected", "correct": 1.0},
        ]}))
        sheet = tmp_path / "sheet.json"
        sheet.write_text(json.dumps({"dims": ["correct"], "cases": [
            {"id": 1, "reference_answer": "r", "human_correct": "yes", "reference_wrong": False},
            {"id": 2, "reference_answer": "r", "human_correct": "yes", "reference_wrong": True},
            {"id": 3, "reference_answer": "old", "human_correct": "yes", "reference_wrong": True},
        ]}))
        ev.cmd_calibrate(types.SimpleNamespace(results=results, score=sheet))
        out = json.loads(capsys.readouterr().out)
        assert out["reference_wrong"] == [2, 3]
        # Case 2 is left out: the judge was still measured against the flagged reference.
        assert (out["correct"]["n"], out["correct"]["exact"]) == (2, 1.0)

    def test_making_a_sheet_without_the_cases_is_refused(self, tmp_path):
        import json
        import types

        results = tmp_path / "results.json"
        results.write_text(json.dumps({"results": []}))
        with pytest.raises(SystemExit, match="--cases"):
            ev.cmd_calibrate(types.SimpleNamespace(
                results=results, score=None, out=tmp_path / "s.json", cases=None, n=1, seed=7, dims="correct"))


class TestAJudgeOutsideThisMachine:
    RESULT = {
        "id": 1, "question": "Q-MARKER", "reference_answer": "R-MARKER", "answer": "A-MARKER",
        "context": "CONTEXT-MARKER", "source": "SOURCE-MARKER", "rank": 1, "proof_in_context": True,
        "correct": 0.0, "faithful": 1.0,
    }
    ARGS = ["--judge-url", "https://judge.example/v1/", "--judge-model", "big"]

    def _rejudge(self, monkeypatch, tmp_path, key, args=ARGS, reply='{"correct": "yes", "reason": "ok"}'):
        """Run the real command line; returns every request that left, and the written run."""
        import json

        sent = []

        class Reply:
            def raise_for_status(self):
                pass

            def json(self):
                return {"choices": [{"message": {"content": reply}}]}

        def fake_post(url, **kwargs):
            sent.append((url, kwargs))
            return Reply()

        monkeypatch.setattr("httpx.post", fake_post)
        monkeypatch.setattr(ev.getpass, "getpass", lambda prompt: key)
        results, cases, out = (tmp_path / n for n in ("results.json", "cases.yaml", "out.json"))
        results.write_text(json.dumps({
            "run": {"answer_model": "m"}, "results": [self.RESULT, {**self.RESULT, "id": 2}]}))
        cases.write_text(json.dumps({"cases": [
            {"id": 1, "status": "accepted", "question": "Q-MARKER", "reference_answer": "R-MARKER"},
            {"id": 2, "status": "rejected", "question": "Q-MARKER", "reference_answer": "R-MARKER"},
        ]}))
        monkeypatch.setattr(sys, "argv", [
            "eval_answers.py", "rejudge", "--results", str(results), "--cases", str(cases),
            "--out", str(out), *args])
        try:
            ev.main()
        finally:
            self.sent = sent
        return json.loads(out.read_text())

    def test_it_receives_the_accepted_cases_question_reference_and_answer_and_no_passage(
        self, monkeypatch, tmp_path
    ):
        self._rejudge(monkeypatch, tmp_path, "secret")
        [(url, request)] = self.sent
        assert url == "https://judge.example/v1/chat/completions"
        assert request["headers"] == {"Authorization": "Bearer secret"}
        [message] = request["json"]["messages"]
        assert all(m in message["content"] for m in ("Q-MARKER", "R-MARKER", "A-MARKER"))
        assert "CONTEXT-MARKER" not in str(request)
        assert "SOURCE-MARKER" not in str(request)

    def test_nothing_is_sent_without_a_key(self, monkeypatch, tmp_path, capsys):
        with pytest.raises(SystemExit, match="nothing was sent"):
            self._rejudge(monkeypatch, tmp_path, "")
        assert self.sent == []
        shown = capsys.readouterr().out
        assert "1 answers would go to big at judge.example" in shown
        assert "A-MARKER" in shown

    def test_the_run_names_the_host_and_claims_no_faithfulness(self, monkeypatch, tmp_path):
        run = self._rejudge(monkeypatch, tmp_path, "secret")
        assert run["run"]["judge_model"] == "big at judge.example"
        assert run["summary"]["answer_correct"] == 1.0
        assert "faithfulness" not in run["summary"]
        assert run["results"][0]["faithful"] is None

    def test_the_key_is_not_written_down(self, monkeypatch, tmp_path, capsys):
        self._rejudge(monkeypatch, tmp_path, "secret")
        assert all("secret" not in p.read_text() for p in tmp_path.iterdir())
        assert "secret" not in capsys.readouterr().out

    def test_a_prompt_that_sends_the_passages_is_refused(self, monkeypatch, tmp_path):
        with pytest.raises(SystemExit, match="v3 only"):
            self._rejudge(monkeypatch, tmp_path, "secret", [*self.ARGS, "--judge-prompt", "v2"])
        assert self.sent == []

    def test_an_unencrypted_address_is_refused(self, monkeypatch, tmp_path, capsys):
        with pytest.raises(SystemExit):
            self._rejudge(monkeypatch, tmp_path, "secret", ["--judge-url", "http://judge.example/v1"])
        assert self.sent == []
        assert "not an https:// address" in capsys.readouterr().err


class TestOllamaModelsRunHere:
    @pytest.mark.parametrize("name", ["gemma4:cloud", "gpt-oss:120b-cloud", "Gemma4:Cloud"])
    def test_a_tag_ollama_forwards_to_its_own_servers_is_refused(self, name):
        with pytest.raises(ev.argparse.ArgumentTypeError, match="Ollama's servers"):
            ev.local_model(name)

    @pytest.mark.parametrize("name", ["mistral", "qwen2.5:14b", "cloudy:7b"])
    def test_a_local_model_is_accepted(self, name):
        assert ev.local_model(name) == name

    def test_the_shipped_ollama_refuses_to_forward(self):
        import yaml

        compose = yaml.safe_load((ev.REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        assert compose["services"]["ollama"]["environment"]["OLLAMA_NO_CLOUD"] == 1


def test_a_draft_is_json_because_the_review_page_opens_nothing_else(monkeypatch, tmp_path):
    import json
    import types

    from src.rag.processor import doc_processor

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "contract.txt").write_text("x")
    passage = "The notice period is ninety days. " * 12
    monkeypatch.setattr(doc_processor, "_load_document_chunks", lambda *a: (True, "", [{"text": passage}]))
    monkeypatch.setattr(ev, "ask_json", lambda model, prompt: {
        "question": "How long is the notice period?", "answer": "Ninety days.",
        "quote": "notice period is ninety days"})
    out = tmp_path / "cases.json"
    ev.cmd_draft(types.SimpleNamespace(corpus=corpus, out=out, seed=7, per_file=3, n=1, model="m"))
    [case] = json.loads(out.read_text(encoding="utf-8"))["cases"]
    assert (case["status"], case["source"], case["proof"]) == (
        "pending", "contract.txt", "notice period is ninety days")


def test_a_question_that_cannot_be_embedded_is_a_failed_case_not_a_missed_passage(monkeypatch, tmp_path):
    import json

    from src.db import db

    cases, out = tmp_path / "cases.json", tmp_path / "run.json"
    cases.write_text(json.dumps({"cases": [{
        "id": 1, "status": "accepted", "question": "q", "reference_answer": "r", "source": "s", "proof": "p"}]}))
    monkeypatch.setattr(db, "initialize", lambda: (True, ""))
    # The real retriever, with an Ollama that has no embedding model to offer.
    monkeypatch.setattr(
        "src.rag.processor.ollama_client.get_embedding_model", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", [
        "eval_answers.py", "run", "--corpus", str(tmp_path), "--cases", str(cases),
        "--out", str(out), "--retrieval-only"])
    with pytest.raises(SystemExit, match="1 case"):
        ev.main()
    written = json.loads(out.read_text())
    [failed] = written["run"]["failed"]
    # The reason too: any crash in the script itself was filed as a failed case as well.
    assert (failed["id"], "No embedding model" in failed["error"]) == (1, True)
    assert written["results"] == []
