"""Compare embedding models and rerankers on a private question set.

`eval_answers.py run --retrieval-only` measures the installed pair. This measures every
combination of the candidates below, through the same retrieval path, on the same cases:

    python scripts/eval_models.py run --cases cases.yaml --corpus DIR --out DIR
    python scripts/eval_models.py report --out DIR

Each embedding model gets a database of its own, `localchat_eval_<name>`, on the configured
server, with the vector column at the model's native width. The application's own database is
never opened. The databases hold the corpus, so they are dropped when the run ends, unless
--keep-databases is given to score a second question set without embedding again.

Every pair is scored twice:

    shipped   under the relevance floors as configured
    open      with both floors off. They were set for the current pair's score scale, so a
              model that wins open and loses shipped needs new floors rather than rejection

The result files hold case numbers, ranks and settings, never text from the corpus. The
`.log` files can name documents: keep them on the machine.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

DATABASE_PREFIX = "localchat_eval_"
METRICS = ("proof_recall", "source_recall@1", "source_recall@5", "source_mrr")
TIMED_QUESTIONS = 3


@dataclass(frozen=True)
class Embedder:
    """An embedding model, its width, and the text it was trained to see before each input."""

    model: str
    dims: int
    query_prefix: str = ""
    document_prefix: str = ""
    in_ollama: bool = True


_INSTRUCT = "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: "

# Permissive licences only: each of these can become a default. The first is what ships.
EMBEDDERS = {
    "nomic": Embedder("nomic-embed-text:latest", 768),
    "nomic-prefixed": Embedder("nomic-embed-text:latest", 768, "search_query: ", "search_document: "),
    "embeddinggemma-2": Embedder(
        "embeddinggemma-2:270m", 768, "task: search result | query: ", "title: none | text: "
    ),
    "qwen3": Embedder("qwen3-embedding:0.6b", 1024),  # the application adds its query prefix
    # The same model cut to the width the schema already has, which it was trained to allow.
    "qwen3-768": Embedder("qwen3-embedding:0.6b", 768),
    "bge-m3": Embedder("bge-m3:latest", 1024),
    # Not in Ollama's library, so it runs through sentence-transformers.
    "harrier": Embedder("microsoft/harrier-oss-v1-0.6b", 1024, _INSTRUCT, in_ollama=False),
}
RERANKERS = {
    "minilm": "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "horizon": "Horizon-Labs/multilingual-reranker-base",
    "bge-v2-m3": "BAAI/bge-reranker-v2-m3",
    "qwen3": "Qwen/Qwen3-Reranker-0.6B",
    "none": None,
}
BASELINE = ("nomic", "minilm")


# ── pure helpers (unit-tested) ────────────────────────────────────────────────

def database_name(embedder: str) -> str:
    return DATABASE_PREFIX + re.sub(r"\W", "_", embedder)


def sign_test(better: int, worse: int) -> float:
    """Two-sided probability of a split at least this uneven if the two arms were equal."""
    n = better + worse
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(better, worse) + 1)) / 2**n
    return min(1.0, 2 * tail)


def paired(arm: list[dict[str, Any]], baseline: list[dict[str, Any]]) -> tuple[int, int]:
    """Questions whose answer passage reached the context in one arm only: (arm, baseline)."""
    before = {r["id"]: r["proof_in_context"] for r in baseline}
    if {r["id"] for r in arm} != set(before):
        raise ValueError("the two arms did not score the same cases")
    better = sum(r["proof_in_context"] and not before[r["id"]] for r in arm)
    worse = sum(before[r["id"]] and not r["proof_in_context"] for r in arm)
    return better, worse


def render(arms: list[dict[str, Any]]) -> str:
    """The comparison as Markdown, best first; aggregates only."""
    from eval_answers import summarise

    lines = []
    for floors in ("shipped", "open"):
        chosen = [a for a in arms if a["floors"] == floors]
        base = next((a for a in chosen if (a["embedder"], a["reranker"]) == BASELINE), None)
        rows = []
        for arm in chosen:
            summary = summarise([{**r, "correct": None, "faithful": None} for r in arm["results"]])
            row = [arm["embedder"], arm["reranker"], *(f"{summary[m]:.3f}" for m in METRICS)]
            for language in ("nl", "en"):
                hits = [r["proof_in_context"] for r in arm["results"] if r["language"] == language]
                row.append(f"{sum(hits)}/{len(hits)}")
            if base:
                better, worse = paired(arm["results"], base["results"])
                row += [f"+{better} / -{worse}", f"{sign_test(better, worse):.3f}"]
            else:
                row += ["", ""]
            rows.append((summary["proof_recall"], summary["source_mrr"], row))
        rows.sort(key=lambda r: r[:2], reverse=True)
        header = ["embedder", "reranker", *METRICS, "nl", "en", "vs baseline", "p"]
        lines += [f"\n### Floors {floors}\n", "| " + " | ".join(header) + " |", "|---" * len(header) + "|"]
        lines += ["| " + " | ".join(row) + " |" for *_, row in rows]
    return "\n".join(lines)


# ── the models under test ─────────────────────────────────────────────────────

def make_client(spec: Embedder) -> Any:
    """An OllamaClient that embeds with *spec* only, and raises where the application degrades.

    Queries reach generate_embedding and passages generate_embeddings_batch, which is what
    lets each get its own prefix without a change to the application.
    """
    from src import config
    from src.ollama_client import OllamaClient

    config.OLLAMA_EMBEDDING_MODEL = spec.model  # stored vectors are labelled with it
    lock = threading.Lock()
    local = None
    if not spec.in_ollama:
        from sentence_transformers import SentenceTransformer

        local = SentenceTransformer(spec.model, trust_remote_code=False)

    class Client(OllamaClient):
        failure: str | None = None

        def get_embedding_model(self) -> str:
            return spec.model

        def _embed(self, texts: list[str]) -> list[list[float]]:
            if local is not None:
                with lock:  # ingest embeds from several threads and the model is not thread-safe
                    vectors = local.encode(texts, prompt="", normalize_embeddings=True).tolist()
            else:
                response = self._session.post(
                    f"{self.base_url}/api/embed",
                    json={
                        "model": spec.model, "input": texts, "dimensions": spec.dims,
                        "options": {"num_gpu": config.OLLAMA_NUM_GPU},
                    },
                    timeout=config.OLLAMA_EMBED_TIMEOUT,
                )
                response.raise_for_status()
                vectors = response.json()["embeddings"]
            if len(vectors) != len(texts) or any(len(v) != spec.dims for v in vectors):
                raise ValueError(f"{spec.model} did not return {len(texts)} vectors of {spec.dims}")
            return vectors

        def generate_embedding(self, model: str, text: str) -> tuple[bool, list[float]]:
            return True, self._embed([spec.query_prefix + text])[0]

        def generate_embeddings_batch(self, model: str, texts: list[str]) -> list[list[float] | None]:
            try:
                return list(self._embed([spec.document_prefix + t for t in texts]))
            except Exception as exc:
                # The batch processor would count this as failed chunks and carry on.
                self.failure = f"{type(exc).__name__}: {exc}"
                raise

    return Client(base_url=config.OLLAMA_BASE_URL)


class Reranker:
    """Stands in for RerankerModel: raw logits, each question and passage scored once.

    Raw, because the relevance floor and the blend weight are on that scale, and a
    one-label cross-encoder otherwise returns a sigmoid the blend would all but ignore.
    """

    def __init__(self, model_name: str) -> None:
        from sentence_transformers import CrossEncoder

        self._name = model_name
        self._model = CrossEncoder(model_name, trust_remote_code=False)
        self._scores: dict[tuple[str, str], float] = {}
        self._timed: list[list[tuple[str, str]]] = []
        self.failure: str | None = None

    def is_available(self) -> bool:
        return True

    def _predict(self, model: Any, pairs: list[tuple[str, str]]) -> list[float]:
        import torch

        return [float(s) for s in model.predict(pairs, activation_fn=torch.nn.Identity())]

    def score(self, query: str, passages: list[str]) -> list[float]:
        pairs = [(query, p) for p in passages]
        if len(self._timed) < TIMED_QUESTIONS:
            self._timed.append(pairs)
        new = [p for p in dict.fromkeys(pairs) if p not in self._scores]
        try:
            if new:
                scores = self._predict(self._model, new)
                if any(math.isnan(s) for s in scores):
                    raise ValueError("a score is not a number")
                self._scores.update(zip(new, scores, strict=True))
        except Exception as exc:
            self.failure = f"{type(exc).__name__}: {exc}"  # retrieval swallows it
            raise
        return [self._scores[p] for p in pairs]

    def cpu_seconds(self) -> float:
        """Median seconds to rerank one question's candidates on the CPU, which the image uses."""
        import statistics

        from sentence_transformers import CrossEncoder

        model = CrossEncoder(self._name, trust_remote_code=False, device="cpu")
        self._predict(model, self._timed[0][:1])
        times = []
        for pairs in self._timed:
            start = time.perf_counter()
            self._predict(model, pairs)
            times.append(time.perf_counter() - start)
        return round(statistics.median(times), 2)


# ── one embedding model, in a process and a database of its own ───────────────

def prepare_database(dims: int) -> str:
    """Connect, migrate, set the vector column to this model's width; returns the workspace to use.

    Searching in a workspace, not across all of them: that is the path a chat takes, and its
    vector search is more thorough than the installation-wide one (SCOPED_HNSW_EF_SEARCH).
    """
    from eval_retrieval import connect_db
    from psycopg import sql

    from src import config
    from src.db import db

    if not config.PG_DB.startswith(DATABASE_PREFIX):
        raise SystemExit(f"refusing to use {config.PG_DB}: not an evaluation database")
    connect_db()
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT atttypmod FROM pg_attribute "
            "WHERE attrelid = 'document_chunks'::regclass AND attname = 'embedding'"
        )
        if cur.fetchone()[0] != dims:
            cur.execute(sql.SQL(
                "ALTER TABLE document_chunks ALTER COLUMN embedding TYPE vector({})"
            ).format(sql.Literal(dims)))
        conn.commit()
    workspace_id = db.workspaces.default_id()
    if workspace_id is None:
        raise SystemExit("the evaluation database has no default workspace")
    return workspace_id


def stored_passages(workspace_id: str) -> tuple[int, list[str]]:
    from src.db import db

    with db.get_connection(scope=workspace_id) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM documents WHERE deleted_at IS NULL")
        documents = cur.fetchone()[0]
        cur.execute("SELECT chunk_text FROM document_chunks WHERE deleted_at IS NULL")
        return documents, [row[0] for row in cur.fetchall()]


def score_cases(cases: list[dict[str, Any]], workspace_id: str) -> list[dict[str, Any]]:
    """Each case's source rank and whether its proof reached the context, as eval_answers does."""
    from eval_answers import normalise, relevance_rank

    from src import config
    from src.rag.processor import _detect_language, doc_processor

    results = []
    for case in cases:
        retrieved = doc_processor.retrieve_context(case["question"], scope=workspace_id)
        context = doc_processor.format_context_for_llm(retrieved, max_length=config.MAX_CONTEXT_LENGTH)
        scored = []
        for r in retrieved:
            reranked = r.metadata.get("rerank_score")
            scored.append((r.filename, r.metadata["combined_score"] if reranked is None else reranked))
        results.append({
            "id": case["id"],
            "language": _detect_language(f"{case['question']} {case['reference_answer']}"),
            "rank": relevance_rank(case["source"], scored),
            "proof_in_context": normalise(case["proof"]) in normalise(context),
        })
    return results


def run_embedder(args: argparse.Namespace) -> None:
    """Embed the corpus with one model and score it with every reranker."""
    from eval_answers import _load_accepted, normalise, pin_retrieval_settings
    from eval_retrieval import ingest_corpus

    from src import config
    from src.rag import reranker as reranker_module
    from src.rag.processor import doc_processor

    spec = EMBEDDERS[args.one]
    settings = pin_retrieval_settings(config)
    cases = _load_accepted(args.cases)
    workspace_id = prepare_database(spec.dims)
    client = make_client(spec)
    doc_processor._ollama_client = doc_processor.retriever._ollama_client = client

    start = time.perf_counter()
    ingest_corpus(args.corpus, workspace_id)
    ingest_seconds = round(time.perf_counter() - start)
    if client.failure:
        raise SystemExit(f"embedding failed during ingest: {client.failure}")
    documents, passages = stored_passages(workspace_id)
    if not passages:
        raise SystemExit("the corpus produced no passages")
    normalised = [normalise(p) for p in passages]
    findable = sum(any(normalise(c["proof"]) in p for p in normalised) for c in cases)

    floors = {
        "shipped": (config.MIN_SIMILARITY_THRESHOLD, config.RERANK_MIN_SCORE),
        "open": (-1.0, -math.inf),
    }
    arms, cpu_seconds = [], {}
    for name in args.rerankers:
        model_name = RERANKERS[name]
        config.RERANKER_ENABLED = model_name is not None
        reranker = Reranker(model_name) if model_name else None
        reranker_module._reranker = reranker
        for label, (min_similarity, min_score) in floors.items():
            config.MIN_SIMILARITY_THRESHOLD, config.RERANK_MIN_SCORE = min_similarity, min_score
            arms.append({
                "embedder": args.one, "reranker": name, "floors": label,
                "results": score_cases(cases, workspace_id),
            })
            if reranker and reranker.failure:
                raise SystemExit(f"{name} failed: {reranker.failure}")
        if reranker and args.time_rerankers:
            cpu_seconds[name] = reranker.cpu_seconds()
    if spec.in_ollama:
        client.unload_model(spec.model)

    settings["MIN_SIMILARITY_THRESHOLD"], settings["RERANK_MIN_SCORE"] = floors["shipped"]
    (args.out / f"{args.one}.json").write_text(json.dumps({
        "embedder": args.one, "documents": documents, "passages": len(passages),
        "cases": len(cases), "findable": findable, "ingest_seconds": ingest_seconds,
        "rerank_cpu_seconds": cpu_seconds, "settings": settings, "arms": arms,
    }, indent=1), encoding="utf-8")


# ── subcommands ───────────────────────────────────────────────────────────────

def missing_models(names: list[str]) -> list[str]:
    from src.ollama_client import OllamaClient

    ok, models = OllamaClient().list_models()
    if not ok:
        raise SystemExit("Ollama does not answer; check OLLAMA_BASE_URL")
    installed = {m["name"] for m in models}
    wanted = {EMBEDDERS[n].model for n in names if EMBEDDERS[n].in_ollama}
    return sorted(wanted - installed)


def drop_databases(names: list[str]) -> None:
    import psycopg
    from psycopg import sql

    from src import config

    with psycopg.connect(
        host=config.PG_HOST, port=config.PG_PORT, user=config.PG_USER,
        password=config.PG_PASSWORD, dbname="postgres", sslmode=config.PG_SSLMODE, autocommit=True,
    ) as conn:
        for name in names:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database_name(name))))


def cmd_run(args: argparse.Namespace) -> int:
    from eval_answers import refuse_inside_repo

    refuse_inside_repo(args.out)
    missing = missing_models(args.embedders)
    if missing:
        print("Missing in Ollama. Pull these first:")
        for model in missing:
            print(f"  ollama pull {model}")
        return 1
    args.out.mkdir(parents=True, exist_ok=True)

    failed = []
    try:
        for n, name in enumerate(args.embedders):
            (args.out / f"{name}.json").unlink(missing_ok=True)
            print(f"{name} ({n + 1}/{len(args.embedders)}) ...", flush=True)
            command = [
                sys.executable, __file__, "run", "--one", name, "--cases", str(args.cases),
                "--corpus", str(args.corpus), "--out", str(args.out), "--rerankers", *args.rerankers,
            ]
            if n == 0:
                command.append("--time-rerankers")
            env = {**os.environ, "PG_DB": database_name(name), "PYTHONIOENCODING": "utf-8"}
            with (args.out / f"{name}.log").open("w", encoding="utf-8") as log:
                code = subprocess.run(command, env=env, stdout=log, stderr=log, check=False).returncode
            if code:
                failed.append(name)
                print(f"  failed; see {name}.log")
    finally:
        if not args.keep_databases:
            drop_databases(args.embedders)
    cmd_report(args)
    return 1 if failed else 0


def cmd_report(args: argparse.Namespace) -> int:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.out.glob("*.json"))]
    if not runs:
        print("no results")
        return 1
    for run in runs:
        print(
            f"{run['embedder']}: {run['documents']} documents, {run['passages']} passages, "
            f"{run['findable']} of {run['cases']} proofs lie within one stored passage, "
            f"embedded in {run['ingest_seconds']} s"
        )
        for reranker, seconds in run["rerank_cpu_seconds"].items():
            print(f"  {reranker}: {seconds} s per question on the CPU")
    print(render([arm for run in runs for arm in run["arms"]]))
    print(
        "\np is per row. With this many rows the best one is partly luck, so confirm a winner on\n"
        "questions that did not choose it before changing a default."
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="embed, score and report")
    run.add_argument("--cases", type=Path, required=True, help="eval_answers.py's reviewed case file")
    run.add_argument("--corpus", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True, help="a directory outside the repository")
    run.add_argument("--embedders", nargs="+", choices=EMBEDDERS, default=list(EMBEDDERS))
    run.add_argument("--rerankers", nargs="+", choices=RERANKERS, default=list(RERANKERS))
    run.add_argument("--keep-databases", action="store_true")
    run.add_argument("--one", choices=EMBEDDERS, help=argparse.SUPPRESS)
    run.add_argument("--time-rerankers", action="store_true", help=argparse.SUPPRESS)
    report = commands.add_parser("report", help="print the tables of an earlier run")
    report.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "report":
        return cmd_report(args)
    if args.one:
        run_embedder(args)
        return 0
    return cmd_run(args)


if __name__ == "__main__":
    raise SystemExit(main())
