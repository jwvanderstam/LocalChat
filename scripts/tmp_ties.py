# ruff: noqa
"""Temporary experiment, removed before merge: tie-breaks scored with the real reranker."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
TB = {"none": "", "id": ", dc.id", "rank": ", ts_rank(dc.chunk_tsv, q.tsq) DESC, dc.id"}


def child(corpus):
    import eval_retrieval as ev
    stub = ev.start_fake_ollama()
    cases = ev.load_cases(ev.DEFAULT_CASES)
    ev.connect_db(); ev.ingest_corpus(corpus, None)
    import src.db.documents as D
    from src.db import db
    from src.utils.scope import ALL_WORKSPACES
    from src.utils.text import content_terms
    state = {}
    def lex(self, query, top_k=5, *a, **k):
        with db.get_connection(scope=ALL_WORKSPACES) as c, c.cursor() as cur:
            cur.execute("""WITH q AS (SELECT to_tsquery('simple', %s) AS tsq)
                SELECT dc.chunk_text, d.filename, dc.chunk_index, ts_rank_cd(dc.chunk_tsv, q.tsq, 32) AS score, dc.metadata, dc.id
                FROM document_chunks dc JOIN documents d ON dc.document_id = d.id CROSS JOIN q
                WHERE dc.chunk_tsv @@ q.tsq AND dc.deleted_at IS NULL AND d.deleted_at IS NULL
                ORDER BY score DESC""" + TB[state["v"]] + " LIMIT %s", [" | ".join(content_terms(query)), top_k])
            return [(r[0], r[1], r[2], r[3], r[4] or {}, r[5]) for r in cur.fetchall()]
    D.DocumentsRepository.search_lexical = lex
    for top_k in (10, 30):
        for v in TB:
            state["v"] = v
            r = ev.score(cases, top_k, None)
            print(f"EXP {corpus.parent.name} top_k={top_k} tie={v:5} r@1={r['recall@1']:.2f} r@5={r['recall@5']:.2f} mrr={r['mrr']:.3f} "
                  + " | ".join(f"{q[:28]}:{k or '-'}" for q, k, _ in r["not_first"]), flush=True)
    os._exit(0)


def run():
    base = Path(tempfile.mkdtemp())
    import psycopg
    procs = []
    for name in ("main", "p604"):
        d = base / name / "docs"
        shutil.copytree(ROOT / "docs", d)
        if name == "p604":
            for f in ("ANSWER_QUALITY", "README"):
                shutil.copy(ROOT / "tests/eval/tmp" / f"{f}.txt", d / f"{f}.md")
        p = subprocess.run([sys.executable, __file__, str(d)], env={**os.environ, "PG_DB": f"ties_{name}"}, capture_output=True, text=True, timeout=900)
        print("\n".join(l for l in p.stdout.splitlines() if l.startswith("EXP")) or p.stderr[-3000:], flush=True)


if __name__ == "__main__":
    child(Path(sys.argv[1])) if len(sys.argv) > 1 else run()
