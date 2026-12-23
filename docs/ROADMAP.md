# Roadmap

What is open, what is parked and what would reopen it, and the debt accepted on purpose.
Finished work is not listed here: [the changelog](../CHANGELOG.md) says what each release
changed, and [the v3 roadmap](history/ROADMAP_V3.md) holds every past ticket with its outcome.
A ticket id you meet in the code or a commit, such as QP-4 or GKB-1, is explained there.

Nothing below is scheduled. Work is picked up when it is wanted, and its measurement comes
before its default changes.

## Open

### Retrieval fits the corpus and the question (RF)

Top-k retrieval with an embedding model trained mostly on English is weak on two kinds of
use: a corpus in another language, and a question about a whole chapter or the whole corpus.
Each item adds a capability with a setting, measured with `scripts/eval_answers.py` against
`tests/eval/answer_baseline.json` before it is offered.

| Item | What it adds | What it needs |
|---|---|---|
| RF-1 | The embedding model is a real choice. `OLLAMA_EMBEDDING_MODEL` is configurable, but the vector columns are fixed at 768 dimensions | An additive migration, and re-embedding as an explicit admin action with progress |
| RF-2 | Section-aware retrieval: a question about a chapter is answered from that chapter | The heading path of each chunk, stored at ingest |
| RF-3 | A configurable reranker, so a multilingual one can replace `cross-encoder/ms-marco-MiniLM-L-6-v2` | Worth measuring after RF-1 |
| RF-4 | A language for the lexical arm. `chunk_tsv` uses the `simple` configuration, so `dienst` and `diensten` do not match | A per-installation setting |
| RF-5 | Overview questions: counts, themes, summaries of everything on a subject | A direction, not a decision; see below |

**RF-5** cannot be reached by retrieving more fragments. The candidates, in the recommended
order: the user chooses *Find* or *Overview*; fixed fields extracted per document at ingest;
summaries per document and section, indexed beside the chunks; a map-reduce over a selection;
summaries of entity communities. Only extracted fields and map-reduce guarantee a complete
answer. Before building any of them, establish that such questions are frequent enough, which
fields to extract, and evaluation cases with a known complete answer, because recall@k does
not measure completeness.

A second model that rewrites or routes the question is out of scope
([ADR-6](ADR.md)).

### Answer quality is measured without being asked (P2-3)

`scripts/eval_answers.py` runs by hand, because no GitHub runner has a model and the corpus is
private. Open:

- A nightly run, on a machine with a model.
- A weekly run with a small CPU-sized model, reported but not blocking.
- Cases that test whether the model resists an instruction planted in a document. The fences
  and flags are tested; the model's obedience is not (GR-1).

### The generation pipeline earns its parts (ADR-6)

- Measure the query planner: the latency it adds against the answers it improves. If it does
  not pay for its call, it is removed.
- State in the code that tools are the fallback for when retrieval finds nothing.
- Rename "multi-hop" to "multi-query", which is what it does.

### An MCP endpoint

Other assistants should be able to search a workspace over MCP. The endpoint authorises each
caller to one workspace, as the workspace API keys do, holds no database credentials of its
own, and is tested against a real client before it ships.

### Deployment patterns (DP)

Someone who wants to run LocalChat should be able to pick the pattern for their environment
and get a working stack. One file per pattern under `docs/deployment/`, in one format: the
environment and its prerequisites, topology, persistent state, how models and images arrive,
security boundaries, the steps to deploy, verify, upgrade and tear down, and known pitfalls.

A pattern is **proven** when its own scripts deploy, verify and tear down twice in a row from a
clean start, without an error or a manual step. A failed cycle or a changed script resets the
count, and a pattern that is not proven says so at its top.

| Item | Pattern | State |
|---|---|---|
| DP-0 | The format, and an index of patterns with their status | Not started |
| DP-1 | Your own PC with Docker Compose | Works, see [DEPLOYMENT.md](DEPLOYMENT.md); has no deploy or tear-down script |
| DP-2 | Scaleway | The scripts exist in `scripts/scaleway/`; they need joining into one cycle, and its cost recording |
| DP-3 | A managed workstation: Windows, WSL2 and a GPU behind a managed network | A candidate until its failing model pull is reproduced (#536). Never bypass TLS or the network controls |

## Parked

| Item | Why | What reopens it |
|---|---|---|
| CONN-2: a user interface for the cloud connectors | Not needed yet. The connector routes work through the API only, and the Google Drive and OneDrive connectors have never been verified end to end | Test cases from the maintainer, or a decision to connect a cloud store |
| PR-1: the pricing plugin, in a private repository | No named need. It also needs three capabilities the core does not have: `storage`, `llm.complete` and `on_route_mount` | A named bid or user that needs it |
| CW-3: an audit log of every state change | `deleted_at` and `deleted_by` cover the integrity rule | A question they cannot answer, such as who changed a document's content, or a deployment where non-repudiation matters |
| OBS-1b: token counts stored per message | The live counters are enough | A need for consumption history that survives a restart |

**What CONN-2 must honour.** Connecting a store is an act of publication: a connector is a
standing pipe from a personal account into a shared workspace.

- The credential stays personal, and a connector uses only its creator's.
- Only a workspace owner creates one.
- The user selects a folder, never the whole drive, under the narrowest OAuth scope that
  allows it.
- The dialog says who can read the result: every member of the workspace, and global admins.
- When the creator loses membership or is retired, syncing stops. Ingested documents stay,
  and their source is marked retired. **Not built:** the sync worker does not check the
  creator's membership or account.

## Known accepted debt

Real, and deliberately not fixed. Each entry names what would change that.

- **One process only.** `AppState`, the metrics collector, the migration runner, connector
  polling and the scheduler keep their state in the process. A second worker or replica makes
  them race or disagree without an error. `UVICORN_WORKERS` is 1 and more than one stops the
  boot ([ADR-1](ADR.md)). *Revisit* before running more than one.
- **`AppState` is a JSON file.** The active model and the RAG parameters live in `STATE_FILE`,
  which the image puts on the `app_data` volume. It persists, but it is not shared between
  processes. The destination is a settings table in Postgres. *Revisit* with the entry above.
- **`OllamaClient` holds five concerns:** chat, embedding, model management, vision and GPU
  information. *Revisit* when one change has to edit two of them; split it into one client per
  concern.
- **Shutdown uses `atexit` and signals, not FastAPI's `lifespan`.** It closes the pools and
  stops the threads correctly today. *Revisit* on a shutdown-ordering bug, or a process manager
  that does not deliver `SIGTERM`.
- **Two PBKDF2 implementations.** `src/services/passwords.py` uses Werkzeug, a dependency held
  for that alone; `src/security_fastapi.py` uses `hashlib` for the bootstrap admin. Both are
  sound, and a mistake in merging them locks users out. *Revisit* when either changes for
  another reason.

## What this does not cover

| Item | Decision |
|---|---|
| Multi-tenant hosting, horizontal scaling | Out of scope: LocalChat is a single-node appliance ([ADR-1](ADR.md)) |
| An asynchronous database layer | Rejected ([ADR-2](ADR.md)) |
| OAuth or single sign-on for users | Deferred to v4.0; the design is in [the authentication plan](history/AUTH_PLAN.md) |
| Purging retired rows on a schedule | Not planned: purging is a separate, deliberate act |
| Automatic contributions to the global tier, and ageing of what is in it | Deferred: people choose what to share |
| Plugin services and hooks without a consumer | Not built ahead of need ([plugin contract](../.claude/rules/plugins.md)) |
| An AMD GPU backend | The interface exists; it needs someone with ROCm hardware |
| A pricing plugin in this repository | Never: the core does not depend on a plugin |
| A breached-password check | Not built: it needs an outbound call an offline appliance should not make |
