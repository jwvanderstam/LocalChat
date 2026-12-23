# Roadmap v3, as it was worked

> This is the v3 plan as it stood at v3.9.0 (2026-12-22): every ticket with what was built,
> what deviated and why. It is a record and is not updated. What is open now is in
> [the roadmap](../ROADMAP.md). Ticket ids in code, tests and commits refer to the entries here.

> **Status:** Active
> **Predecessor:** v2.0 completed May 2026 (dual-stack migration, JWT revocation, Alembic migrations, CI integration tests, chat.js ES modules).

v3.0 targets six workstreams: **repository hygiene & single-framework consolidation** (a clean, remnant-free codebase on one web framework, FastAPI), **data integrity hardening** (Clark-Wilson compliance), **role-based access control** (admin / user / viewer), **two-tier knowledge architecture** (Global Knowledge Base + workspace-scoped projects), **environment-aware model management** (only offer models that fit the hardware), and **a plugin contract** that lets plugins extend the application without destabilising the core.

The guiding constraint across all of them: **the core stays stable and clean.** Plugins may request services and hooks; they may never define core interfaces or become a dependency the core cannot build without. See the "Plugin Contract" section in `CLAUDE.md` and [`.claude/rules/plugins.md`](../../.claude/rules/plugins.md).

**Hardening plan:** [`PRODUCTION_PLAN.md`](PRODUCTION_PLAN.md) holds the production-grade hardening track (ADR-1/ADR-2 and sprints PG-0..PG-8) from the 2026-08-04 external audit. It was a *gate on this roadmap*, not a parallel one: Sprints 8-14 below could not start until its Exit Criteria were green. **All eight criteria are green and the gate was lifted on 2026-08-31** — Sprints 8-14 are un-queued and the freeze rule is over. Confirmed bugs were always exempt from that gate, per the Sprint 5 precedent.

**Quality plan (added 2026-10-22):** [Initiative 12](#initiative-12--quality-plan-architecture-8-and-maturity-8) takes the 2026-10-22 audit's findings and its architecture and maturity scores (7.0 each) to 8 over roughly twelve part-time weeks. It ran ahead of Sprints 10-14, because its Phase 2 built the service layer the plugin contract's service catalogue wraps, so PC-1..PC-3 waited for it rather than being built twice. It finished on 2026-11-11 with QP-10, released as v3.6.0. The execution order is under the [Sprint Plan](#sprint-plan).

---

## Initiative 1 — Repository Hygiene and Web-Stack Coherence

Make the repository clean, professional, and free of migration-era remnants, and finish consolidating onto a single web framework (FastAPI). Sequenced first: one fix (the `.claude/` ignore rule) blocks the Plugin Contract initiative, and clearing the ground keeps every later diff reviewable.

> **Status legend:** ✅ done this session · 🔬 needs investigation before acting · ⬜ not started. Items marked ✅ are merged to `main`.

---

### HK-1 — Tutorial-era remnant removal ✅ (done, committed)

Verified by inspection and fixed on `chore/repo-hygiene`:
- Stripped `# WEEK n` / `Phase 4.5` markers from `.env.example` and five test docstrings; removed the orphaned ASCII underlines left behind.
- `.gitignore`: replaced the wholesale `.claude/` ignore with a precise rule — track `.claude/rules/`, keep `worktrees/` and `settings.local.json` ignored. **This unblocks the Plugin Contract work** (Initiative 6).
- Added `.claude/rules/plugins.md` (the plugin contract) and `.claude/rules/python.md` (was untracked); added the Plugin Contract section to `CLAUDE.md`.

> Reality check: the repo was already in good shape. No stray `.DS_Store`, no `_old`/`_backup` files, no leaked `.env`, no tracked build artefacts. The original "shabby / full of garbage" concern was mostly unfounded — the genuine remnants were the WEEK markers and the items below.

---

### HK-2 — Commit hygiene ✅ (verified — no action needed)

The originally-flagged "shabby commit messages" concern did not survive inspection. `git log` shows consistent Conventional Commits with scopes (`fix(security)`, `docs(roadmap)`, `deps`), clean Dependabot handling, and an already-done dead-doc cleanup (`734d103`). 

- **Going forward only:** keep the existing convention; optionally add a commit-message lint to CI (see HK-3).
- **Never rewrite `main` history** — it is good, and rewriting shared history is destructive.

---

### HK-3 — Config consolidation ✅ (done, committed)

`ruff.toml` and `pytest.ini` absorbed into `pyproject.toml` (`[tool.ruff]`, `[tool.pytest.ini_options]`, `[tool.coverage.*]`). `sonar-project.properties` left at root (SonarCloud expects it there). Dependencies remain in `requirements.txt`; PEP 621 metadata deferred — adding it would require a full package restructure with no current benefit.

Doc files moved to `docs/`: `MIGRATIONS.md`, `INTEGRATION_TESTS.md`, `ROADMAP.md`. Root now holds only entrypoints, tooling config, and container/infra files.

---

### HK-4 — Single-framework consolidation: eliminate Flask ✅ (done, merged #105)

> **Outcome:** Flask removed from all of `src/` and `requirements.txt`. The dead `init_monitoring`/`init_request_id` were not blindly deleted — metrics and request-id were **ported** to FastAPI middleware (`MetricsMiddleware`, `RequestIdMiddleware`), filling the observability gap the migration had left. MCP servers already on FastAPI from the earlier port.

The dual-stack migration (Flask → FastAPI) stalled mid-way. The goal is one framework. Progress and remaining work:

**Done this session (committed on `refactor/mcp-servers-fastapi`):**
- Ported the three MCP domain servers (`local_docs`, `web_search`, `cloud_connectors`) and their shared `mcp_servers/base.py` from Flask/WSGI to FastAPI/ASGI. JSON-RPC 2.0 contract preserved and verified in-container (health, tools/list, tools/call, unknown tool/method, malformed body, error-leak guard all behave identically). `docker-compose.yml` switched from gunicorn to uvicorn for all three.

**Remaining — and this needs investigation first, not blind deletion:** 🔬

Four `src/` files still import Flask: `monitoring.py`, `utils/request_id.py`, `utils/logging_config.py`, `utils/workspace.py`. Call-site analysis shows `init_monitoring()` and `init_request_id()` have **no live caller** — they were wired into the deleted `app_factory.py`. **But** the current FastAPI app (`app_fastapi.py`) has only a security middleware — **no Prometheus metrics and no request-id middleware**. 

This means the choice per capability is **port-or-delete, decided by evidence**:
- If a capability genuinely lost its home in the migration (likely the case for metrics and request-id tracing) → **port it to FastAPI middleware**, because deleting it silently drops observability the project used to have. This is filling a gap, not cleanup.
- If a capability is truly redundant (FastAPI already covers it elsewhere) → **delete the dead Flask version**.

**Steps:**
1. Confirm whether Prometheus metrics and request-id tracing exist anywhere in the live FastAPI path. (Preliminary finding: they do not.)
2. For each missing capability, port to FastAPI middleware (`@app.middleware("http")` for request-id; an ASGI metrics middleware or `prometheus-fastapi-instrumentator` for metrics).
3. For each genuinely redundant Flask helper, delete it and its dead tests.
4. Reconcile `utils/workspace.py` (the dual Flask/FastAPI helper) to FastAPI-only.
5. Once no `src/` file imports Flask: remove `Flask`, `Flask-JWT-Extended`, `Flask-Limiter`, `Flask-CORS` from `requirements.txt`, and delete the migration-era "remove once ported" comment. Confirm JWT/rate-limiting/CORS have FastAPI equivalents already in the live app before removing their Flask packages.

**Acceptance:** `git ls-files | xargs grep -l "import flask\|from flask"` returns nothing under `src/`; Flask packages gone from `requirements.txt`; metrics and request-id verified working on the FastAPI app; full test suite green.

> Why this is the right call: the Flask remnants are not a deliberate second-framework choice — they are dead wiring from an unfinished migration. The only real risk is deleting a capability that lost its home rather than porting it; step 1 exists precisely to catch that.

---

### HK-5 — Documentation rot: sync rules and overview with FastAPI reality ✅ (done, merged #105)

The dual-stack migration left several docs describing the old Flask structure (`src/routes/`, `src/app_factory.py` — both gone):
- `.claude/rules/architecture.md` — describes Flask blueprints, `app_factory.py`, Flask SSE. Rewrite to the real structure: `src/routes_fastapi/` router-per-domain, `create_app()` in `app_fastapi.py` + `bootstrap_app()` in `app_bootstrap.py`, and the subsystems the current doc omits entirely (`agent/`, `graph/`, `memory/`, `performance/`). **Done:** rewritten to the real structure (verified — `architecture.md` now describes `routes_fastapi/`, `app_fastapi.py`, and async generators; `overview.html` has no Flask references).
- `.claude/rules/testing.md` — remove/relabel the "Flask routes (legacy `src/routes/`)" block referencing `create_app(testing=True)`.
- `.claude/rules/file-map.md` and `CLAUDE.md` — fix stale `app_factory.py` / `src/routes/` references.
- `templates/overview.html` — user-facing page still shows "Flask App", "Flask App Factory: `src/app_factory.py`", and an Nginx→Flask architecture diagram. Highest-visibility rot (users see it). Update to FastAPI.
- `docs/DEPLOYMENT.md` — `SECRET_KEY` described as "Flask session signing key"; verify against the FastAPI app and correct.

Sequence HK-5 **after** HK-4 so the docs describe the post-consolidation reality, not a moving target.

---

### HK-6 — Regression guard (the hygiene IVP) ✅ (done, merged #105)

A `repo-hygiene` CI job, required on every PR to `main`, failing on:
- tracked files matching `.gitignore` patterns (artefacts that slipped in),
- presence of `.DS_Store`, `Thumbs.db`, `*.bak`, `*.swp`,
- a tracked `src/` file importing Flask (locks in the single-framework outcome of HK-4),
- (warning-level) commit messages not matching the Conventional Commits prefix.

This is the integrity-verification procedure for cleanliness and for single-framework: once clean, the job keeps it clean without relying on discipline.

**Out of scope:** rewriting `main` history; module renames or code moves (refactoring, kept in separate diffs).

**Files across HK:** `.gitignore` ✅, `.env.example` ✅, `.claude/rules/*` (✅ plugins/python; ⬜ architecture/testing/file-map), `CLAUDE.md` (✅ plugin section; ⬜ flask refs), `mcp_servers/*` ✅, `docker-compose.yml` ✅, `src/monitoring.py` + `src/utils/*` ⬜, `requirements.txt` ⬜, `templates/overview.html` ⬜, `docs/DEPLOYMENT.md` ⬜, new `pyproject.toml` ✅, `.github/workflows/` ⬜.

---

### Web-stack coherence: sync/async (HK-7 to HK-10)

Eliminating Flask (HK-4 ✅) gave one framework; it did not make the async/sync boundary coherent. FastAPI is async, but the two heaviest I/O paths are still sync (`psycopg`, `requests`), and handlers split ~32 async / ~66 sync by accident, not design. These tickets make the boundary deliberate and lay the cheap foundations that keep a future scale-up (sovereign RAG platform, many concurrent users) from becoming a codebase-wide rewrite.

**Framing — foundation, not premature optimisation.** The decision rule is *foundation or blockade at scale*, not *does it block measurably today*. A load test on a single GPU would mislead: the VRAM budget (MM-1) saturates after 1-2 concurrent generations, so the event-loop never becomes the visible bottleneck locally. That result would say "async doesn't matter" — true today, false the moment inference runs on shared/remote infrastructure. Measurement informs priority; it does not gate the work.

> **Sequencing within Initiative 1:** HK-4 (remove Flask) is done. HK-7, HK-8, HK-9 are cheap and act on the remaining FastAPI stack; HK-10 is deferred behind an explicit scale trigger.

---

### HK-7 — Seal the data-access boundary ✅ (done, merged #116)

The real insurance against async's contagion. Async is "colour": making the DB async forces every caller up the stack to become async too, and that call-graph **grows with the codebase** — so deferring the conversion makes it *more* expensive over time, not less. The fix is not "go async now" but to ensure all DB access already flows through the `db/` layer, so the async choice lives behind one boundary instead of every call-site.

Full coupling audit completed (#116):
- Confirmed all route handlers and RAG code reach the DB exclusively through `src/db/` mixins — no stray connection calls outside the layer.
- `DocumentProcessor` and `retrieve_context` now receive `db` and `ollama_client` by constructor injection rather than importing module-level singletons, making them independently testable.
- `ConnectorRegistry` access in `connector_routes.py` moved to `request.app.state.connector_registry` (was a direct module import).
- `RetrievalResult` named tuple replaces bare tuples returned by `retrieve_context()` — typed, readable, future-proof.
- `AppState` I/O extracted behind a `state_file` parameter — test runs skip all file I/O; production path unchanged.
- `ChatService` extracted from `api_routes.py` into `src/services/chat.py` — route handlers are now thin HTTP plumbing; all business logic in the service layer.
- Ollama liveness check and running-models cache made non-blocking: background daemon threads own all live HTTP; request path reads only cached values, eliminating head-of-line blocking when Ollama is loading a model.

---

### HK-8 — Port the Ollama client to async ✅ (done, merged)

`requests.Session` → `httpx.Client` (sync admin/embedding) + `httpx.AsyncClient` (async inference). The three inference methods (`generate_chat_response`, `generate_chat_completion`, `test_model`) are now `async def`. `describe_image` kept sync to avoid async contagion into the document ingest pipeline (`rag/loaders.py` → `rag/processor.py`), which must remain synchronous.

Async contagion cascaded up through `ToolExecutor.execute`, `QueryPlanner.plan`, `MemoryExtractor.extract/_call_llm`, and all route handlers that call them (`api_routes.py`, `model_routes.py`, `longterm_memory_routes.py`). `pytest-asyncio` added (`asyncio_mode = "auto"` in `pyproject.toml`) so `async def` test functions run without explicit markers. All affected unit and integration tests updated to use `AsyncMock` for awaitable mocks and async generator helpers for streaming mocks.

---

### HK-9 — Make the handler boundary intentional ✅ (done, merged)

The async contagion from HK-8 established a clean, deliberate boundary. Chat SSE handlers (`_generate_sse`, `_retrieve_plan_and_memory`, `_stream_chunks_with_fallback`), model testing (`test_model` route), and long-term memory extraction are `async def` — they genuinely await `OllamaClient` calls. Admin/sync handlers that don't do async I/O remain `def` (FastAPI runs them in a threadpool). No `async def` handler makes a direct blocking call.

---

### HK-10 — Database async ⬜ 🔬 (deferred; scale-triggered; largest/riskiest)

Explicitly **not now**. Verified still sync (`psycopg` + `ConnectionPool`). Because HK-7 seals the boundary, this becomes a one-layer change whenever it triggers — regardless of how much the app has grown.

- **Trigger (not a date):** real multi-user adoption **and** inference running off the local GPU, so the event-loop becomes the actual bottleneck. *Make this concrete before relying on it — e.g. "more than N concurrent users" or "inference moved to separate infra" — or it becomes a wish that never fires.*
- `psycopg` async mode (`AsyncConnection`/`AsyncConnectionPool`) or evaluate `asyncpg`; convert the hot read path (retrieval, chat) only — admin/CRUD stays sync.
- **Acceptance:** retrieval no longer blocks the event-loop under load; tests green.

**Out of scope:** blanket "everything async" (rejected — async added only where it earns its place); `ThreadPoolExecutor` fan-out and streaming SSE (already correct, untouched).

---

## Initiative 2 — Clark-Wilson Compliance

The Clark-Wilson integrity model requires that no delete operation leaves referentially-linked data in an inconsistent state. The current codebase has ~12 hard-delete operations across CDI tables. All of them will be converted to soft-delete state transitions.

**CDIs in scope:** `documents`, `document_chunks`, `conversations`, `messages`, `users`, `workspaces`, `memories`, `annotations`, `connectors`

---

### CW-1 — Document soft-delete (pilot ticket) ✅ (done, merged #119)

**Why first:** Documents are the highest-integrity CDI. Chunk IDs are embedded in citation references inside conversation history. A hard-deleted document currently produces ghost citations — the conversation record references a chunk that no longer exists, and no IVP can repair it.

**Schema changes (Alembic migration):**
```sql
ALTER TABLE documents        ADD COLUMN deleted_at  TIMESTAMPTZ;
ALTER TABLE documents        ADD COLUMN deleted_by  UUID REFERENCES users(id);
ALTER TABLE document_chunks  ADD COLUMN deleted_at  TIMESTAMPTZ;
```

**Behaviour changes:**
- `DELETE /api/documents/{id}` → sets `deleted_at`, `deleted_by`; does not touch chunks immediately
- All document SELECT queries → add `WHERE deleted_at IS NULL`
- Chunk retrieval in RAG → add `WHERE deleted_at IS NULL` to similarity search
- Citations → resolve against all chunks (including soft-deleted) so existing conversation history remains valid; UI can surface a "source retired" indicator
- New admin endpoint `DELETE /api/documents/{id}/purge` → hard-deletes only if no conversation cites any chunk from this document; returns 409 otherwise
- File on disk → moved to a `uploads/retired/` sub-directory on soft-delete; physically removed only on purge

**Tests required:**
- Unit: `delete_document` sets `deleted_at`, does not remove rows
- Unit: `purge_document` raises precondition error when citations exist, succeeds when none
- Integration: upload → chat (creates citation) → soft-delete → confirm RAG excludes it → confirm citation still resolves → purge blocked by citation
- Integration: upload → soft-delete → purge succeeds when no citations

**Files:** `src/db/documents.py`, `src/routes_fastapi/document_routes.py`, `src/rag/retrieval.py`, Alembic migration

---

### CW-2 — Full CDI soft-delete sweep ✅ (done, merged #124, #126)

Apply the same pattern to all remaining CDIs. Each sub-item is one migration + one mixin change + route update.

| Sub-ticket | Table(s) | Hard-delete locations today |
|---|---|---|
| CW-2a | `conversations`, `messages` | `db/conversations.py` — `delete_conversation`, `clear_conversations` |
| CW-2b | `users` | `db/users.py` — `delete_user` |
| CW-2c | `workspaces` | `db/workspaces.py` — `delete_workspace` |
| CW-2d | `memories` | `db/memories.py` — `delete_memory`, `clear_memories` |
| CW-2e | `annotations` | `db/annotations.py` — `delete_annotation` |
| CW-2f | `connectors` | `db/connectors.py` — `delete_connector`, `delete_document_by_filename` |

**Shared pattern for each sub-ticket:**
1. Alembic migration: add `deleted_at TIMESTAMPTZ`, `deleted_by UUID` columns
2. Mixin: replace `DELETE FROM` with `UPDATE ... SET deleted_at = NOW(), deleted_by = %s`
3. All SELECT queries in that mixin: add `WHERE deleted_at IS NULL`
4. Route: delete endpoint soft-deletes; purge endpoint (admin-only) hard-deletes with precondition
5. Unit tests for both operations

**Cross-cutting concern — purge preconditions:**

| CDI | Purge blocked when... |
|---|---|
| conversation | conversation is shared across workspaces or cited in a memory |
| user | user owns documents, workspaces, or has active conversations |
| workspace | workspace contains documents or conversations |
| memory | memory is referenced in a conversation context |
| annotation | annotation is included in an export |
| connector | connector has synced documents that are active |

---

### CW-3 — Audit log ⏭️ (deferred to v4.0)

Once soft-delete is in place everywhere, a single `audit_log` table can record all CDI state transitions (create, update, retire, purge) with actor, timestamp, and before/after state snapshot. This is the IVP layer — a query over `audit_log` can reconstruct the integrity state at any point in time.

**Deferred to v4.0 — decided 2026-08-05.** It was always written as a stretch goal; this records the decision rather than leaving it to drift.

Two reasons, in order of weight:

1. **It would be built on a moving foundation.** `TQ-1` deletes the testing bypass (`app.state.testing` in `_is_rbac_bypassed()`), which changes who the *actor* is on an unauthenticated request. An audit log whose actor column is populated before that lands would record `NULL`/`'anonymous'` for a class of transitions that will shortly have a real identity — and a backfill of an audit trail is a contradiction in terms.
2. **The integrity property it verifies already holds without it.** Soft-delete is complete across all nine CDIs (CW-1, CW-2a–f), so no IVP currently fails for want of history. `deleted_at` + `deleted_by` is the minimum the Clark-Wilson section of `CLAUDE.md` requires, and that minimum is met.

**Re-review trigger:** the first time a question is asked that `deleted_at`/`deleted_by` cannot answer — "who changed this document's content, and when" rather than "who retired it" — or before any multi-user deployment where non-repudiation matters. Revisit after `TQ-1`, not before.

---

## Initiative 3 — Role-Based Access Control

LocalChat has **two** role tiers, and the distinction is the whole initiative:

| Tier | Column | Vocabulary | Answers | Enforced by |
|---|---|---|---|---|
| Global | `users.role` | `admin`, `user` | "what may you do to the system?" | `require_admin_dep` — 23 call sites |
| Per-workspace | `workspace_members.role` | `viewer`, `editor`, `owner` | "what may you do *in this workspace*?" | `check_workspace_access` — 5 call sites (BUG-3) |

Read-only access is a **workspace** concern, so it is the workspace tier that needs enforcing. The global tier stays `admin`/`user` and is not extended.

---

### RBAC-1 — Enforce the workspace role tier ✅ (done; #219-#221, fixes #222, #223, #225)

> **Rewritten 2026-08-04.** The original ticket proposed adding `viewer` as a third `users.role` plus a new `require_role_dep`. That is superseded: a workspace-scoped `viewer`/`editor`/`owner` tier already exists — table, DB mixin, member-management routes, `_ROLE_LEVELS` hierarchy, and a correct enforcement dependency. Building a global `viewer` alongside it would have created two different roles with the same name at different tiers. This ticket adopts what exists instead of duplicating it. The original text is in git history at `961d0bd`.

**Scope decisions (confirmed 2026-08-04):**

1. **Adopt the workspace tier.** No global `viewer`; `users.role` stays `admin`/`user`. RBAC-1 wires the existing mechanism into routes rather than inventing a parallel one.
2. **A viewer sees every document in workspaces they belong to.** Membership is the boundary. No per-document ACL, no sharing concept — retrieval already filters on `workspace_id` alone, and adding an ACL check inside the hot RAG query is not warranted.
3. **A viewer may export conversations they participated in.** *(Assumption, not yet confirmed — flip this one row if wrong.)* Export reformats content the viewer can already read on screen, so blocking it restricts the format rather than the access. **Re-review trigger:** if a workspace is ever shared with someone outside the organisation — an external client, an auditor — revisit whether export is a capability separate from read.

**Permission matrix — workspace tier**

Global `admin` short-circuits all of these, as it already does in `check_workspace_access`.

| Capability | owner | editor | viewer |
|---|---|---|---|
| Chat / query the workspace | ✓ | ✓ | ✓ |
| View document list and all workspace documents | ✓ | ✓ | ✓ |
| View own conversation history | ✓ | ✓ | ✓ |
| Export own conversations | ✓ | ✓ | ✓ |
| List workspace members | ✓ | ✓ | ✓ |
| Upload documents | ✓ | ✓ | — |
| Delete (soft) documents | ✓ | ✓ | — |
| Manage own conversations | ✓ | ✓ | — |
| Annotate chunks | ✓ | ✓ | — |
| Edit workspace settings / system prompt | ✓ | — | — |
| Add / remove / re-role members | ✓ | — | — |
| Delete the workspace | ✓ | — | — |
| Contribute to the GKB (GKB-2) | ✓ | — | — |

Global-tier capabilities are unchanged and remain `admin`-only: system settings, RAG parameters, user management, purge of any CDI, reranker training.

---

**Blocking prerequisite — today nobody is a member of anything.**

Verified 2026-08-04: `create_workspace` (`src/db/workspaces.py:30`) inserts into `workspaces` and returns; it never writes a `workspace_members` row, and the route (`workspace_routes.py:67`) does not either. The auto-created `Default` workspace (`src/db/connection.py:473`) has no members by construction. `add_workspace_member` is reachable only through the member routes.

So enforcing membership across the route surface — which is precisely what this ticket does — **locks every non-admin user out of every workspace**. This is not a backfill footnote; it is a code defect.

**Resolved 2026-08-04 (done, ahead of the rest of RBAC-1):**

- ✅ `create_workspace` now records its creator as `owner`, in the same transaction as the workspace insert — a committed workspace with no owner is the unreachable state the parameter exists to prevent. The route resolves the caller and passes it.
- ✅ Backfill migration `0014_rbac1_backfill_workspace_members.py`, per the decisions below. (Originally numbered 0012, which collided with the existing `0012_hybrid_search_tsvector.py` — alembic silently resolved the duplicate revision id in favour of one file and dropped the other, so the backfill was unreachable on every database until it was renumbered. Verified applied against a live instance afterwards.) There is no `created_by` column on `workspaces` (only `deleted_by`, from CW-2c), so ownership of existing workspaces could not be inferred from data — it had to be chosen.
  - Every global **admin** becomes `owner` of every live workspace. Admins already short-circuit workspace checks, so this grants no new access; it makes ownership explicit and leaves no workspace unmanageable.
  - Every other live user becomes `editor` on the default workspace — exactly what they can do today, so the upgrade is behaviour-neutral rather than a silent removal of upload rights.
  - `ON CONFLICT DO NOTHING` throughout, so an explicitly assigned role always beats a backfilled one and re-running can neither promote nor demote.
  - The default workspace is resolved as the oldest live one, matching `get_default_workspace_id()`, rather than by matching the name `Default`, which can be renamed.
- ✅ **Clark-Wilson interaction, decided:** `purge_user` (`src/db/users.py:191`) keeps its precondition — it still refuses to purge a user holding any membership row. Purging becomes a deliberate two-step TP: revoke memberships, then purge. Cascading the delete was rejected because the precondition exists precisely to stop a referenced entity vanishing, and weakening it for convenience is what Clark-Wilson is meant to prevent.

---

**Implementation:**
- ✅ Wire `check_workspace_access` into every workspace-scoped route at the matrix role — done, 33 routes across 6 routers via the shared `routes_fastapi/_authz.deny()` helper. Header-scoped routes (documents, conversations, chat, annotations) pass `workspace_id=None`; scope resolves through `get_workspace_id` and **falls back to the default workspace** when the client sends no `X-Workspace-ID`. That fallback is deliberate: the header is optional and the frontend omits it until `localStorage` holds an active workspace, so erroring instead would break every fresh browser session.

> **Resolved 2026-08-05.** `DELETE /api/documents/{id}` now requires `editor` in the workspace rather than global `admin`, matching the matrix: whoever may upload may also retire. The operation is a soft-delete — the row stays, `deleted_at` is set, citations still resolve — so it is reversible by design. `/purge`, which is not, remains admin-only. The route also stopped taking its `deleted_by` from `require_admin_dep`, which under the RBAC bypass returned the literal string `'anonymous'` into a `UUID REFERENCES users(id)` column; with no identity it now writes NULL.

> **Note for the plugin contract:** the `identity` service that plugins consume (`require_role(min_role)`, `.claude/rules/plugins.md`) is backed by the **workspace** dependency, not a global one — a plugin declaring `PLUGIN_MIN_ROLE = "viewer"` means viewer *in the active workspace*. PC-1 exposes it as a service; plugins never read JWT claims directly.

**Files:** `src/security_fastapi.py`, `src/db/workspaces.py`, `src/routes_fastapi/*.py`, a backfill migration under `migrations/versions/`, `static/js/`

**Tests required:**
- Unit: each workspace-scoped route rejects a caller below its matrix role, and accepts at or above it
- Unit: `create_workspace` records the creator as `owner`
- Unit: global `admin` passes every workspace check without a membership row
- Unit: a viewer may export a conversation; an editor may upload; a viewer may not
- Integration: a freshly created workspace is immediately usable by its creator — the regression that the missing membership row would cause
- Migration: backfill produces exactly one `owner` per existing workspace

**Out of scope:** the global tier (`users.role` gains no values); per-document ACLs; the full route-surface audit (that is RBAC-2).

---

### RBAC-2 — Route permission audit ✅ (done)

A systematic pass over every route — not just workspace-scoped ones — to assign the correct minimum role at the correct tier, and to document the result as a permission matrix in `docs/`.

Two inputs from BUG-3 that this ticket exists to generalise: routes had *coverage* without having *authorisation* (the whole suite runs with the RBAC bypass on, so tests passed through checks that never ran), and a correct enforcement dependency sat with zero call sites while the routes it was written for kept their own broken checks. The audit must therefore check that each route has a check **and** that a test exercises it with the bypass off.

> **Outcome (2026-08-05).** The route table was enumerated from source, not from memory: **102 routes, of which 49 had no authorisation check at all** — and none of those did an internal check either. The sharpest were `POST /api/models/pull` and `DELETE /api/models/delete` (anyone could fill the disk or delete the model everyone uses) and `POST /api/plugins/reload` (re-executes plugin code in-process). Result: 18 public by decision, 11 authenticated, 46 workspace-scoped, 27 admin. Documented in [`PERMISSIONS.md`](../PERMISSIONS.md), generated from the handlers so it records what is enforced rather than what was intended.
>
> Decisions taken: model management is admin (node-wide — disk, VRAM, everyone's model); connectors are workspace-`owner` (they hold credentials and feed one workspace); `/metrics` and the repo-docs viewer stay public.
>
> **A first attempt broke every guarded route.** `require_auth(request)`, called directly rather than through `Depends`, hit the unresolved `Depends` sentinel and returned 401 for *every* caller including valid tokens — the same defect fixed in `get_current_user_id` in #217, still present in its sibling. Caught by the one test asserting a permitted caller still passes. That is the half of a security test suite that is easy to omit and the only half that catches over-tightening.
>
> **Not done here:** the mechanical version. TQ-1 in [`PRODUCTION_PLAN.md`](PRODUCTION_PLAN.md) introspects the route table in CI so a new unguarded route fails by default. This audit is a snapshot; TQ-1 is the ratchet, and it deletes the testing bypass that hid all of this.

---

## Initiative 4 — Global Knowledge Base (GKB)

### Background

Workspaces are project containers — isolated knowledge silos scoped to a team and a deliverable. But certain plugins (pricing, competitive intelligence, risk scoring) need to learn from patterns that emerge *across* all projects, not just within one. A single-tier workspace model cannot serve both needs.

**The two-tier pattern:**

```
┌─────────────────────────────────────────────────┐
│           GLOBAL KNOWLEDGE BASE (GKB)           │
│  Narrative knowledge contributed from projects.  │
│  No workspace_id. Readable by all plugins.       │
└────────────────┬────────────────────────────────┘
                 │ contributes on close ↑
                 │ global context on query ↓
    ┌────────────┴──────┐   ┌───────────────────┐
    │   Project A        │   │   Project B        │
    │   (Workspace)      │   │   (Workspace)      │
    └───────────────────┘   └───────────────────┘
```

- **GKB** — `document_chunks` rows with `workspace_id = NULL`. Same pgvector infrastructure; no schema invention.
- **Contribution** — a deliberate human act by the workspace owner. Not automatic. Not a pipeline.
- **Knowledge form** — fuzzy narrative (retrospectives, lessons learned), not structured facts. Vector retrieval handles fuzziness natively.

> **Decoupling note:** GKB-1 delivers a generic, plugin-agnostic capability — `scope="hybrid"` in `retrieve_context()`. It is "done" when a generic hybrid query works, proven by a test that has nothing to do with any plugin. No GKB core ticket references pricing. Pricing consumes this capability later (PR-1) as one of several possible consumers; if pricing slips or is abandoned, GKB is unaffected.

---

### GKB-1 — Schema and two-tier retrieval ✅ (built 2026-10-09)

> **Built differently from the text below, which predates row-level security (P2-1b).**
> Decided with the maintainer on 2026-10-09; the ticket text is kept as written.
> - **The columns are on `documents`**, not `document_chunks`: a chunk has no
>   `workspace_id` (0017 gives it its document's), and contributions are chosen per document.
> - **Global = `workspace_id IS NULL AND contributed_at IS NOT NULL AND archived_at IS NULL`.**
>   NULL alone would admit a purged workspace's retired documents (`ON DELETE SET NULL`). A
>   CHECK forbids a contributed document that keeps a workspace.
> - **Read-only under RLS** (migration 0019): a `FOR SELECT` policy on `documents` and
>   `document_chunks` opens the tier to any *scoped* transaction; writes still need 0017's
>   `workspace_id = scope`. "No scope, no rows" still holds.
> - **The parameter is `knowledge_scope`**, since `scope` already names the workspace
>   `Scope`. A filename or source filter keeps `hybrid` to the workspace: it names the
>   documents to answer from.
> - Not yet reachable from any route — that is GKB-2.


**Schema changes (Alembic migration):**
- `document_chunks.workspace_id` is already nullable in practice — confirm the column allows NULL; add index on `workspace_id IS NULL` for global-tier queries.
- Add `contributed_at TIMESTAMPTZ`, `contributed_by UUID`, `archived_at TIMESTAMPTZ` to `document_chunks` for GKB-tier rows. This supports staleness management without polluting project chunks.
- Add `source_project_id UUID` (references `workspaces.id`, nullable) — provenance for contributed chunks.
- Add `outcome VARCHAR(32)` and `sector VARCHAR(128)` metadata columns on contributed chunks (structured envelope around fuzzy content).

**Retrieval changes (`src/rag/retrieval.py`):**
- Add `scope: Literal["local", "global", "hybrid"] = "local"` parameter to `retrieve_context()`.
- `local` — existing behaviour, `WHERE workspace_id = %s`.
- `global` — `WHERE workspace_id IS NULL AND archived_at IS NULL`.
- `hybrid` — run both queries, merge results, deduplicate, re-rank. The existing reranker handles merged result sets naturally.

**Tests:** unit tests for each scope mode; integration test confirming hybrid merge returns results from both tiers — **using seeded generic chunks, no plugin involved.**

---

### GKB-2 — Contribution workflow ✅ (backend 2026-10-19; UI 2026-10-20)

> **Backend built differently from the text below.** Decided with the maintainer on
> 2026-10-10 and 2026-10-19; the ticket text is kept as written.
> - **Contributing needs a global admin**, not just `ws:owner`: any user can create a
>   workspace and own it, so an owner-only guard would let anyone publish into the tier
>   every workspace reads (the reasoning of D3). Withdrawing stays `ws:owner`.
> - **Collisions:** a live contribution is unique per `(filename, source_project_id)`
>   (migration 0020). Two projects can both contribute `retro.md`; re-contributing from the
>   same project updates in place, keeping the global document's id. Keyed on the
>   project's id rather than a name prefix, so renaming a workspace cannot fork a copy.
> - **A copy, not a re-ingest:** the document and its live chunks, embeddings included,
>   are copied on an unscoped connection. Archiving sets `archived_at` + `archived_by`.
> - **The listing is per document** (`GET /api/gkb/documents`), since contributions are
>   chosen per document (GKB-1). **No narrative field:** an owner who wants one writes it as
>   a document and contributes that.
> - **The UI is on the Documents page**, not a workspace settings page (there is none): a
>   global admin ticks documents and confirms a review listing each one and whether it
>   replaces a shared copy; an owner withdraws all. A document with a live contribution is
>   tagged "shared globally". `/api/users/me` answers `can_contribute`/`can_withdraw`, so
>   the page compares no role names. `GET /api/gkb/documents` has no screen yet.
> - **Chat reading the tier** — exposing `knowledge_scope` (with the API-key refusal below) —
>   was its own ticket, so contributions could be checked before anyone read them. Done in
>   [GKB-3](#gkb-3--chat-reads-the-global-tier--added-2026-10-22-built-2026-10-23-sprint-24) (#467).

A workspace owner (or admin) marks a project as contributing to the GKB. They select which documents cross the project boundary and approve a contribution narrative before ingestion.

**Backend:**
- `POST /api/workspaces/{id}/contribute` — accepts a list of `document_ids` and an optional `narrative` (free text). Ingests selected documents into the GKB tier (`workspace_id = NULL`) with contribution metadata. The narrative, if provided, is ingested as an additional chunk.
- `DELETE /api/workspaces/{id}/contributions` — archives all GKB chunks contributed from this workspace (`SET archived_at = NOW()`). Does not hard-delete (Clark-Wilson).
- `GET /api/gkb/chunks` — admin endpoint; lists all GKB chunks with provenance and metadata.

**UI:**
- "Contribute to Global Knowledge" action on the workspace settings page (owner-only).
- Document selector with optional narrative text area.
- Review screen showing what will be contributed before confirmation.

**Guardrails:**
- **A workspace API key never reaches the global tier** (decided 2026-10-09): its scope
  "cannot be overridden" ([WORKSPACE_API_KEYS.md](../WORKSPACE_API_KEYS.md)). Whatever route
  first exposes `knowledge_scope` refuses `global`/`hybrid` to a key.
- **Contributing is an unscoped TP** — RLS refuses a scoped insert of a global row (0019),
  which is the point. It must set `contributed_at`, `contributed_by`, `source_project_id`.
- **Filenames collide across contributions.** `documents_filename_workspace_uidx` allows
  one live document per filename among *all* NULL-workspace rows, so two projects cannot
  both contribute `retro.md`. Decide the naming (or the index) before the endpoint ships.
- Contribution requires workspace `owner` role (not `editor` or `viewer`).
- Admin can revoke a contribution (archive) without deleting the workspace.
- Contributed documents are tagged in the workspace document list as "shared globally."

---

### GKB-3 — Chat reads the global tier ✅ (added 2026-10-22; built 2026-10-23, Sprint 24)

> **Built as written, plus three things the text did not name.**
> - **A selector in the chat:** Workspace / Workspace + shared / Shared only, remembered like
>   the RAG and Web toggles. Without it only API clients could reach the tier.
> - **The aggregator and MCP are skipped for a non-local question.** Their document tools
>   search one workspace, so a global question would have been answered from the workspace
>   alone, with no sign of it.
> - **The sources panel keys citations by tier as well as name**, so a contribution never
>   merges into a workspace document that shares its filename.
>
> The acceptance's integration half is GKB-1's
> `test_retrieval_reads_each_tier_through_the_application`: against Postgres, one question
> returns the workspace's document for `local`, the contribution for `global` and both for
> `hybrid`. It does not rank the two, so "a global chunk that would otherwise rank first"
> is proven only as "the contribution matches the question and `local` still leaves it
> out". GKB-3 adds the request plumbing on top, unit-tested through the route.

GKB-1 built the tier and GKB-2 fills it, but no chat request can reach it yet: retrieval
takes `knowledge_scope` and nothing exposes it. Until this lands, a contribution is stored
and never used in an answer. That gap was deliberate, so contributions could be checked
before anyone read them. It should not outlive Initiative 12's Phase 1.

- `knowledge_scope` (`local` | `global` | `hybrid`, default `local`) on the chat request
  model, passed through to `retrieve_context`.
- **A workspace API key is refused `global` and `hybrid`** (the 2026-10-09 decision under
  GKB-2's guardrails): a 403, not a silent downgrade to `local`.
- Citations name the tier, so an answer drawn from a contribution says so.

**Why Sprint 24, before the refactor moves chat:** it is about three days, and doing it
before QP-4 reaches the conversations and chat aggregate means the refactor moves it with
its tests already in place. Doing it after would let feature work collide with the
refactor, which is the plan's highest-likelihood risk.

**Acceptance:** a key asking for `global` gets 403 with nothing retrieved; a session user
asking for `hybrid` gets a citation from a contribution and one from their workspace; the
default stays `local`, proven by a global chunk that would otherwise rank first.

---

## Initiative 5 — Model Management: Environment-Aware Availability

A small but real constraint: the deployment hardware has a finite memory budget for models, and the main LLM, the embedding model, and the cross-encoder reranker all compete for it. Model management must treat "fits in the environment" as a hard limit, not a runtime surprise. Because LocalChat is self-hosted across heterogeneous hardware (NVIDIA, AMD, Apple, CPU-only), this must be vendor-neutral.

---

### MM-1 — Vendor-neutral, environment-aware model availability ✅ (done, merged #120)

**Why:** A model selected without regard to the memory budget causes a hard OOM at load, a runtime error mid-inference, or silent CPU-offload that destroys throughput. Today nothing prevents this. Only models that fit — at the configured quantisation and context length, after reserving headroom for embeddings, reranker, and KV-cache — should be selectable.

**Two memory models, not four backends.** The key design decision: hardware splits into two memory models, and the abstraction is built around them rather than around vendors.

| Memory model | Meaning | Backends |
|---|---|---|
| **Dedicated pool** | A separate VRAM pool the model owns; budget is a hard, queryable number | NVIDIA, AMD |
| **Shared pool** | Model memory is a fraction of system RAM shared with the OS; budget = total minus an OS reservation | Apple (unified memory), CPU-only |

Everything downstream of detection — footprint estimation, the selection filter, the load guard, the UI — is a single shared codepath. VRAM is VRAM regardless of who made the card. Only **detection** and **container passthrough** are hardware-specific. This is the same inward-only discipline as the plugin contract: the budget logic does not depend on what GPU sits underneath.

**The `GpuBackend` interface.** One job: report `(backend_name, memory_model, total_mb, free_mb)`. Concrete implementations:

| Backend | Status | Detection | Container access |
|---|---|---|---|
| NVIDIA | **Built + tested** (RTX 5070) | `nvidia-smi --query-gpu=memory.total,memory.free`, or NVML | NVIDIA Container Toolkit (`--gpus`) |
| Apple (Metal) | **Built + tested** | Unified memory via `sysctl`; reserve OS fraction | n/a |
| CPU-only | **Built + tested** | Budget = configured fraction of system RAM | n/a |
| AMD | **Interface defined, implementation open** | `rocm-smi --showmeminfo vram` or `amdsmi` — *community-contributed, untested against real ROCm hardware* | ROCm passthrough (`--device=/dev/kfd --device=/dev/dri`) |

NVIDIA and Apple together validate the abstraction: they exercise both memory models (dedicated vs. shared). An AMD contributor supplies only the detection parser; the dedicated-pool budget behaviour is inherited from the NVIDIA-tested path, keeping the open contribution small and low-risk.

**Detection order at startup:** probe NVIDIA → AMD → Apple → CPU; first that responds wins. The selected backend and memory model are logged once. `GPU_BACKEND` (default `auto`) lets an admin force one; forcing `amd` without the implementation returns a clear error, never a silent failure.

**Implementation:**
- Footprint per Ollama model: weights at active quantisation + KV-cache sized to context length. Vendor-independent, single codepath.
- Reserved overhead: embedding model + reranker + `MODEL_VRAM_HEADROOM_MB` (default ~1500).
- For the shared-pool model, additionally subtract an OS reservation (`SHARED_POOL_OS_RESERVE_MB`, default ~3000) so the model never starves the host.
- Selection API / UI dropdown lists only models where `footprint + overhead <= budget`. Oversized models are greyed-out with a backend-named reason ("requires ~X GB, Y GB available on <backend>"), never silently hidden.
- ~~Hard load guard: a direct oversized load is rejected with a clear error rather than allowing OOM/offload.~~ *Never wired: the guard had no caller and was removed as dead code (#485), and its escape-hatch setting with DEL-3 (2026-11-30). The fit check is advisory: the Models page disables activating a model that will not fit, and the server refuses none.*

**Config keys:**
- `GPU_BACKEND` (default `auto`) — `auto | nvidia | amd | apple | cpu`
- `MODEL_VRAM_HEADROOM_MB` (default 1500) — safety margin above computed footprint
- `SHARED_POOL_OS_RESERVE_MB` (default 3000) — OS reservation for shared-pool backends

**Tests required:**
- Unit: each built backend parser (NVIDIA, Apple, CPU) handles its tool's real output and a "tool absent" case without crashing
- Unit: `detect()` falls through the probe order correctly when earlier probes return nothing (mocked)
- Unit: dedicated-pool vs. shared-pool budget computation (shared subtracts OS reserve)
- Unit: footprint estimator returns sane values for a known model at a given quantisation + context length
- Unit: selection filter excludes oversized, includes fitting — identical assertion across both memory models
- ~~Unit: a direct oversized load raises, unless the escape hatch is set~~ (the guard went in #485)
- Unit: forcing `GPU_BACKEND=amd` returns a clear not-implemented error
- Integration: with a mocked constrained budget, the model-list endpoint returns only fitting models, each oversized one carrying a backend-named reason

**Files:** new `src/gpu/backends.py` (the `GpuBackend` interface + NVIDIA/Apple/CPU implementations + AMD stub), `src/gpu_monitor.py` (refactor existing NVIDIA-specific detection onto the abstraction), `src/ollama_client.py` (footprint estimation, load guard), model selection route, `static/js/` (greyed-out dropdown with backend-aware reason).

**Note for later:** footprint estimation is a heuristic — quantisation schemes and KV-cache growth vary, and vary the same way across vendors, so the estimator stays single-codepath. Start conservative on headroom; calibrate against real readings (`nvidia-smi` on the RTX 5070, Activity Monitor on the Mac). The AMD parser must be verified on real ROCm hardware before its stub is promoted from "untested."

---

### MM-2 — Runtime resource isolation ✅ (done, merged #210)

> **Status (2026-08-03):** both halves are now done. The Ollama-lifecycle bullet landed in `d548f4d` — `OLLAMA_MAX_LOADED_MODELS` and `OLLAMA_KEEP_ALIVE`, live in `docker-compose.yml` (the limit was subsequently raised from 1 to 2). The container-limits bullet landed in `#210`, though not via the `mem_limit`/`cpus` keys this ticket proposed: limits are set as `deploy.resources.limits.memory` + `cpus` on all nine services, each overridable per-environment (`DB_MEM_LIMIT`, `OLLAMA_CPU_LIMIT`, `APP_MEM_LIMIT`, …). That places them *inside* the existing `deploy:` blocks rather than beside them — Ollama's GPU `reservations.devices` and its new `limits` now sit in one block, which is why the ticket's "the `deploy:` blocks are reservations, not limits" framing no longer describes the file.
>
> Memory *reservations* were tried and reverted within the PR (`13f037f`). `reservations.memory` maps to Docker's `--memory-reservation`, a soft floor the kernel reclaims toward under pressure — setting it on PostgreSQL would have made it a *likelier* eviction victim, the opposite of the intent. Postgres is instead protected by bounding the services that would crowd it out. The reasoning is recorded inline in `docker-compose.yml` so it isn't re-litigated.

MM-1 stops you selecting a model too large to *load*. MM-2 stops a *running* model from starving the rest of the stack. Distinct risk: an Ollama generation that consumes all memory can take down PostgreSQL or the ingestion worker on the same host. MM-1 is about fit-at-load; MM-2 is about isolation-at-runtime.

- **Container limits:** set `mem_limit` and `cpus` per service in `docker-compose.yml` so no single container (Ollama especially) can exhaust the host. Reserve headroom for the DB and worker.
- **Ollama model lifecycle:** set `OLLAMA_MAX_LOADED_MODELS` and `OLLAMA_KEEP_ALIVE` so the inference server doesn't hold multiple models in VRAM simultaneously or pin one indefinitely — directly complements the MM-1 VRAM budget.
- **Acceptance:** under a deliberate memory-pressure test, a heavy inference does not crash or starve the DB/worker; limits documented in `docker-compose.yml`.

> Scope note: this is deployment/infrastructure config, not application code — low risk, high resilience value. Pairs naturally with MM-1 (fit-at-load + isolation-at-runtime = complete resource story).

---

## Initiative 6 — Plugin Contract

The mechanism that lets plugins extend LocalChat without the core ever depending on them. This initiative builds the catalogue of services and hooks, the manifest loader, the reference echo plugin, and the enforcing CI gate. It is **pricing-free** — pricing is not mentioned in any PC ticket. Pricing is the first external consumer (Initiative 7), validated *against* this contract.

> **Sequencing:** PC tickets build the contract against a trivial reference plugin. The contract is proven generic before any domain plugin consumes it. This inverts the earlier plan where pricing was the reference implementation — the reference is now core-owned and domain-free.

> **Re-sequenced 2026-10-22: PC-1..PC-3 run after Initiative 12's Phase 2; PC-4 runs in it.**
> PC-1's `retrieval`, `storage` and `identity` handles wrap the core's services. Today those
> are a `Database` mixin stack and authorisation spread across handlers, and QP-4 replaces
> both. Built now, the catalogue would wrap code that is about to be deleted. `identity`, for
> instance, names `require_workspace_role_dep`, which QP-1 deletes as dead. PC-4 depends on
> none of that, and it is a ratchet like QP-3's, so it moves into QP-3.

---

### PC-1 — Service catalogue and manifest loader ✅ (built 2026-11-11)

> **As built.** Four of the spec's points were decided differently by the maintainer on
> 2026-11-11, and `.claude/rules/plugins.md` was amended to match:
> - `retrieval` takes no `workspace_id`. It searches the workspace the request was
>   authorised for, so a plugin cannot aim a search at one its caller was never admitted to.
>   The tier is capped by `PLUGIN_SCOPE`, and a workspace API key gets `local` only.
> - `PLUGIN_MIN_ROLE` is enforced by the core, not by the plugin: the tool executor hides a
>   tool from the model below its minimum role and refuses it if named anyway. The roles are
>   the real ones (viewer < editor < owner, then admin); the workspace guard records the
>   caller's, and the chat route binds it for the stream. `identity` only reads.
>   `require_workspace_role_dep`, which the spec named, was deleted by QP-1.
> - `storage` is deferred until a consumer needs it, and so is `llm.complete`: tools run
>   synchronously inside the chat stream, so a completion from one needs that changed first.
> - A plugin without `setup(services)` still loads, as *legacy*, so the release stays a minor.
>
> The built-in tools stay on the core directly: they are core code, and the contract governs
> plugins. Building it found two loader bugs, fixed here: an empty registry was swapped for
> the global one, and a reload recorded no tools, so a later unload left them registered.

**Current foundation (do not rebuild from scratch).** The following already exists and works:
- `src/tools/registry.py` — `ToolRegistry` with `@register` decorator, JSON-schema export, execute-by-name, `unregister` for hot-reload.
- `src/tools/plugin_loader.py` — file-based loader: scans `plugins/*.py`, dynamic import, per-plugin load/unload/hot-reload, error isolation, `PLUGIN_META` dict support.
- `src/tools/builtin.py` — 4 built-in LLM tools (`search_documents`, `list_documents`, `get_current_datetime`, `calculate`) registered at import time.
- `GET /api/plugins`, `POST /api/plugins/reload` — already live admin endpoints.
- `plugins/example_plugin.py` — working demo (`word_count`, `reverse_text`).

PC-1 **extends** this foundation: it adds the manifest contract, service injection, and the `PluginServices` provider. It does not replace or rewrite what is already there.

**What it builds:** the inward-facing capability surface plugins request by name.

- A `PluginServices` provider assembled at startup, exposing handles: `retrieval` (wraps `retrieve_context` incl. `scope`), `llm` (wraps `OllamaClient`), `storage` (namespaced DB handle + optional Clark-Wilson helpers), `config` (validated access to declared keys), `identity` (wraps the workspace-tier check — `check_workspace_access` / `require_workspace_role_dep`; there is no global `require_role_dep`, see RBAC-1).
- Manifest reading in `src/tools/plugin_loader.py`: parse `PLUGIN_SCOPE`, `PLUGIN_MIN_ROLE`, `PLUGIN_CONTRIBUTES`, `PLUGIN_HOOKS`, `PLUGIN_CONFIG`; validate; register config keys; inject service handles.
- A malformed/failing manifest disables that plugin and logs; startup proceeds.

**Migration items bundled into PC-1:**
- `plugins/example_plugin.py` currently does `from src.tools.registry import tool_registry` directly — importing a core internal. When PC-1 lands, convert it to use the injected service handle and update `plugins/README.md` to reflect the new contract. Retire it when PC-3 delivers `plugins/_echo/`, which supersedes it as the canonical reference.
- `src/tools/builtin.py` — `search_documents` and `list_documents` do lazy singleton imports (`from ..rag import doc_processor`, `from ..db import db`) inside the function body. Migrate them to use the `retrieval` and `storage` service handles respectively so built-in tools follow the same contract as plugin tools.

**Files:** `src/tools/plugin_loader.py`, new `src/plugins/services.py`, `src/config.py` (dynamic key registration), `src/tools/builtin.py`, `plugins/example_plugin.py`, `plugins/README.md`

**Tests:** unit per service handle (mock backend); unit for manifest validation (good + malformed); manifest config keys land in config service with defaults.

---

### PC-2 — Hook bus and core scheduler ✅ (built 2026-11-13)

> **As built.** Three points were decided by the maintainer on 2026-11-13, and
> `.claude/rules/plugins.md` was amended to match:
> - `emit()` is synchronous. The tool loop calls it through `asyncio.to_thread`, so a slow
>   subscriber cannot stall the event loop.
> - `on_route_mount` is deferred until a consumer needs it: plugins load in `bootstrap_app()`,
>   after `create_app()` has assembled the routers, so a contributed router needs a later mount.
> - One daemon thread ticks every `SCHEDULER_TICK_SECONDS` (default 3600). The reranker's
>   fine-tune subscribes and runs on the first tick a week after its last attempt, on a
>   monotonic clock; the `threading.Timer` it replaces is gone.
>
> Two departures from the spec below. `on_document_ingested` fires from
> `DocumentProcessor.ingest_document()` only: `SyncWorker` ingests through it, so emitting in
> both would announce one document twice. And `on_tool_invocation` fires from the LLM tool
> loop (`src/tools/executor.py`), not `src/agent/tool_router.py`, which dispatches the
> aggregator's retrieval rather than tool calls; only a tool the caller was permitted is
> announced, with its name and source and not its arguments. A plugin subscribes with a
> module function named after the hook.


**What it builds:** the core-to-plugin event surface, and the generic scheduler that replaces ad-hoc timers.

- A lightweight hook bus: `emit(hook_name, payload)` in core code; subscribers registered from manifests. A raising subscriber is logged and skipped.
- Hooks wired: `on_document_ingested` (emit from `SyncWorker._handle_event()` and `rag/processor.py`), `on_tool_invocation` (via `src/agent/tool_router.py`), `on_route_mount` (app assembly in `src/app_fastapi.py`).
- A single core scheduler emitting `on_scheduler_tick`, replacing the bespoke `threading.Timer` in `_init_reranker_scheduler`. The reranker becomes the first tick subscriber — proving the generic scheduler against an existing core consumer, not a plugin.

**Files:** new `src/plugins/hooks.py`, `src/connectors/worker.py`, `src/rag/processor.py`, `src/agent/tool_router.py`, `src/app_fastapi.py`, `src/app_bootstrap.py`

**Tests:** unit for emit-with-no-subscribers (no-op); unit for raising-subscriber-is-isolated; integration confirming reranker still fine-tunes as a tick subscriber.

---

### PC-3 — Reference echo plugin ✅ (built 2026-11-15)

> **As built.** The maintainer decided on 2026-11-15 to put the fixture at
> `tests/fixtures/plugins/_echo.py`, one file rather than `plugins/_echo/`: the loader loads
> top-level files only, so a package would have needed loader code for this one fixture, and
> under `tests/` it survives `core-without-plugins` without an exception. The handles and the
> bus already had unit tests, so `tests/unit/test_echo_contract.py` proves them together:
> loaded by the real loader, its tool called by a model through the real tool loop, inside a
> request. `plugins/example_plugin.py` is deleted.

**What it builds:** the core's own fixture that exercises every service and hook with no domain logic.

- `plugins/_echo/` — declares a manifest using all hooks, requests every service, and does nothing but echo. Lives in-core as a test fixture, not a private plugin.
- Each service and hook gets a generic test driven by echo.
- **Retire `plugins/example_plugin.py`** in this same PR: it predates the contract and is superseded by `_echo/` as the canonical reference. Remove it and update `plugins/README.md` to point to `_echo/` instead.

**Files:** `plugins/_echo/`, `tests/plugins/test_echo_contract.py`, ~~`plugins/example_plugin.py`~~ (deleted)

---

### PC-4 — Plugin-absent CI gate (the architectural IVP) ✅ (built 2026-10-23; required since 2026-10-30)

> **Built 2026-10-23 with QP-3** as the `core-without-plugins` job. It deletes everything in
> `plugins/` but the README, then runs `ruff` and the fast suite; locally, the docs and
> plugin tests pass without `example_plugin.py`, so nothing had leaked. Required since
> 2026-10-30. PC-3 put the echo fixture under `tests/`, so the exception below was never needed.

**What it builds:** the enforcement that makes the whole initiative durable.

- New `core-without-plugins` job in `.github/workflows/tests.yml`: empties `plugins/` (echo fixture excepted) and removes private plugin paths, then runs the fast suite (`pytest -m "not (slow or ollama or db)"`) plus `ruff`.
- Required to pass on every PR to `main`. Red = a plugin dependency leaked into the core.

**Files:** `.github/workflows/tests.yml`

**Tests:** the job *is* the test. A deliberate temporary leak (core importing echo) must turn it red in CI verification, then be reverted.

---

## Initiative 7 — Pricing Plugin (first external consumer)

> **Status: ⏸️ Parked (2026-11-22).** Not in scope for single-GPU self-hosted deployment. Design artefacts exist in the private Atos/Eviden repo (`LocalChat_PricingRAG_Design_v2.1.docx`). The earlier trigger, "revisit after PC-4", passed on 2026-10-23 without a decision being recorded. It is replaced: **reopen when a named bid or user needs price-to-win, and not before P2-3's answer-quality items close.** A price-to-win narrative is RAG output, so it inherits retrieval's ceiling: on 2026-11-21 the passage holding the answer reached the model in 64% of questions.

The pricing plugin is the **first consumer** of the plugin contract — not its reference implementation, and not part of the core. It lives in a private Atos/Eviden repository as a directory overlay. The core neither imports it nor tests against it; the `core-without-plugins` gate proves this on every PR.

Full design: `LocalChat_PricingRAG_Design_v2.1.docx` (private repo).

---

### PR-1 — Pricing plugin against the contract ⏸️ (parked 2026-11-22)

> **What it would need first.** Three core capabilities that are deliberately unbuilt, each proven against the echo fixture before pricing uses it (pricing is never the first consumer):
> `storage` (open: who migrates a plugin's tables, and whether row-level security applies), `llm.complete` (tools run synchronously inside the chat stream, so the tool loop
> changes first) and `on_route_mount` (plugins load after the app is assembled). If it reopens, `llm.complete` comes first: it is the largest of the three and the one other
> plugins would use too. The spec below predates the contract as built (PC-1..PC-3): tools register through `tools.register`, not `on_tool_invocation`, which only reports a
> call that has run; and retrieval is `retrieve(query, knowledge_scope, top_k)`, capped by `PLUGIN_SCOPE`, searching the workspace the request was authorised for.

**What it builds:** price-to-win analysis for an active project, entirely through consumed capabilities.

- Manifest: `PLUGIN_SCOPE = "hybrid"`, `PLUGIN_MIN_ROLE = "viewer"`, `PLUGIN_CONTRIBUTES = False`.
- Query flow: extract context from question + active workspace → `retrieval.retrieve(scope="hybrid")` for cross-project patterns and project specifics → `llm.complete()` for the price-to-win narrative.
- Structured pricing tables created via the `storage` service (namespaced; Clark-Wilson soft-delete helpers applied; no core→plugin FKs).
- Pricing tools registered via `on_tool_invocation`; structured extraction via `on_document_ingested`; feedback evaluation via `on_scheduler_tick`; pricing routes via `on_route_mount`.
- No worldview engine and no private cross-project table: cross-project intelligence is GKB retrieval (`scope="hybrid"`) plus the human-curated contribution workflow (GKB-2).

**Depends on:** PC-1..PC-4 (contract), GKB-1 (hybrid retrieval), RBAC-1 (identity service).

**Tests (private repo):** consumer-side only; the core's gate is unaffected by their presence or absence.

---

## Initiative 8 — Bug Fixes

Two concrete bugs surfaced while wiring an external Discord bot to `/api/chat` via n8n. Both confirmed by code inspection plus a live curl test against the running instance, not just symptom reports.

**Scheduled as Sprint 5 (re-evaluated 2026-08-01); both shipped 2026-08-02.** Both were originally queued in Sprint 6 behind RBAC-1, a ticket blocked on an open scope question. Neither bug depended on that question, and both affected answers users were getting then — one silently crossed a workspace boundary, the other dropped attribution. They ran first, and the re-evaluation was borne out: each turned out to have a second, undescribed half (see the outcome notes below) that would have kept growing behind an unrelated gate.

---

### BUG-1 — Long-term memory is not scoped to workspace ✅ (done, merged #208)

**Confirmed:** `MemoryRetriever.retrieve()` (`src/memory/retriever.py`) takes no `workspace_id` parameter at all, and is called from `chat.py`'s `retrieve_plan_and_memory()` with no workspace argument. This is asymmetric with document RAG: `get_rag_context()` / `doc_processor.retrieve_context()` correctly filter by `workspace_id` (verified live — a curl call scoped to the "Localchat" workspace with the `X-Workspace-ID` header returned only Localchat-tagged document sources, correctly excluding "Default"-workspace docs on the same instance). Long-term memory has no equivalent filter, so it is effectively database-global regardless of which workspace a request is scoped to.

**Effect:** a client scoped to one workspace (e.g. the Discord bridge, scoped to "Localchat") can have memories formed in a completely different workspace's conversations surface in `memory_context` and bleed into the answer.

**Fix:**
- Add `workspace_id` (and likely `additional_workspace_ids`, mirroring the doc-RAG signature) to `MemoryRetriever.retrieve()`.
- Thread it through from `retrieve_plan_and_memory()` (needs its own new `workspace_id` param) up to the `api_chat` call site in `api_routes.py`, where `workspace_id` is already resolved via `get_workspace_id(request)`.
- Check whether the `memories` table already has a `workspace_id` column; if not, this is a migration, not just a query change — follow the CW-2 soft-delete migration pattern for consistency.

> **Outcome (#208):** the fix was larger than this ticket described, in a way worth recording. The roadmap framed BUG-1 as a *read*-path problem, but `insert_memory` never wrote `workspace_id` at all — the column has existed since migration `0003` and was always NULL. Adding the read filter alone would have "fixed" the leak by making every memory invisible, so both directions had to move together: the write path now records the workspace, `is_duplicate_memory` is scoped to it (unscoped, a memory in one workspace suppressed creating the same one in another — the write-side face of the same isolation failure), and `get_unextracted_conversations` returns it so an extracted memory inherits its conversation's workspace. `get_all_memories` needed the filter too; the management listing leaked the same rows.
>
> No migration was required — the column already existed and the instance holds zero memories (the feature is off by default), so nothing to backfill. Memories with no workspace stay invisible to a scoped query because `ANY(...)` never matches NULL, which follows from construction rather than an added clause. Unscoped callers still see everything, matching `documents.py`'s existing convention rather than inventing a stricter one. 22 new tests, 18 of which fail against the pre-fix code.

---

### BUG-2 — Enhanced web search (DuckDuckGo) results never reach citations ✅ (done, merged #209)

**Confirmed:** `WebSearchProvider.search()` (`src/rag/web_search.py`) returns `WebSearchResult` objects carrying full `title` / `url` / `snippet` metadata. But `get_web_context()` (`src/services/chat.py`) discards that structure — it calls `format_web_context()` and returns only a formatted text blob for the LLM prompt. `retrieve_contexts()` populates the `sources` list solely from `get_rag_context()` (local documents); no equivalent source entries are ever created for web results.

**Effect:** in "enhance" mode, the model's answer is genuinely grounded in fetched web content (the data does reach the prompt), but the citation/source list returned to the client never reflects the web sources used — content without attribution.

**Fix:** extend `retrieve_contexts()` so that when `fields["enhance"]` is true, it appends web-derived entries (title, url) to `sources`, shaped closely enough to the existing local-doc source dicts that the frontend citation renderer can handle both without a special case.

> **Outcome (#209):** done as described, plus a second occurrence this ticket missed. The same omission existed independently in the aggregator path — `ToolRouter._web_search()` hardcoded `"sources": []` on both its MCP and direct branches. Fixing only `retrieve_contexts()` would have left the bug reachable by turning `AGGREGATOR_AGENT_ENABLED` on. Telling detail: `AggregatorAgent._dedup_sources` already carried a branch for sources without a `chunk_id`, commented "(e.g. web results)" — the consumer had been written for data the producer never sent.
>
> Both call sites now share `to_source_dict()` in `src/rag/web_search.py`, placed next to `WebSearchResult` so neither consumer imports the other's internals. A web result is shaped like a document source: `filename` carries the title (url as fallback) so the existing grouping key works, and `chunk_id` is null so the panel doesn't offer a chunk-context link that only exists for ingested documents. `ui.js` renders a source carrying a url as a link, making a web citation verifiable rather than just named. 20 new tests (15 initially, 5 more after SonarCloud's new-code gate correctly caught that every existing test set `MCP_ENABLED=False`, leaving the MCP branch — the one parsing the structured `results` array — entirely uncovered).

---

### BUG-3 — Workspace member routes had no authorisation ✅ (done, merged #217)

**Found 2026-08-04** while confirming RBAC-1's scope. Five workspace routes were reachable without membership. Confirmed by probing the pre-fix code directly, not by inspection alone:

| Route | Pre-fix behaviour |
|---|---|
| `POST /api/workspaces/{id}/members`, no token | **200** — member written |
| `GET /api/workspaces/{id}/members`, no token | **200** — members disclosed |
| `DELETE /api/workspaces/{id}`, authenticated non-member | **500** |
| `PUT`/`DELETE /api/workspaces/{id}/members/{uid}`, authenticated non-member | **500** |

Two distinct defects, and the second masked the first:

1. **No check at all** on the two `/members` routes. `POST` is a privilege-escalation primitive — an unauthenticated caller adds themselves as `owner`, then legitimately passes every later owner check. Neither route declared a `Depends`, and no router- or app-level auth dependency backs them up.
2. **Fail-open role check** on the other three: `if role is not None and role != "owner"`. A non-member gets `role is None`, skips the branch, and proceeds. Unreachable in practice, because `get_current_user_id(request)` — called directly rather than via `Depends` — hit `credentials.credentials` on an unresolved `Depends` sentinel and raised `AttributeError` first. So those three routes never worked at all outside demo/test mode.

**Why the tests never caught it:** the whole existing suite runs with `state.testing = True`, which trips `_is_rbac_bypassed` and short-circuits every check. The routes had coverage; none of it exercised authorisation.

**Fix:** a single `check_workspace_access(request, workspace_id, min_role)` in `src/security_fastapi.py`, called by all five routes. It denies on `role is None`, honours the bypass consistently with `require_admin_dep`, and takes `workspace_id` explicitly — a dependency declaring its own would have it bound as a *query* parameter and authorise against the wrong workspace. `_enforce_workspace_role` delegates to it so the dep RBAC-1 will adopt cannot drift from the fix.

> **Scope note:** deliberately narrow. It does not wire `require_workspace_role_dep` into routes or audit the rest of the surface — that is RBAC-1 and RBAC-2. The ad-hoc checks this deletes were going to be replaced anyway; closing a live hole two weeks earlier was worth the throwaway. The regression tests are not throwaway — they become the proof that RBAC-1 wired the dependency correctly.

---

### BUG-4 — A workspace owner can ingest another user's cloud drive ✅ (done, merged #308)

**Found 2026-08-24** while re-deriving DEL-1b's removal surface from the code, per Chapter 9's rule that a plan is not evidence. Confirmed by reading the create path end to end.

The credential model is per-user and correct: `oauth_tokens` is keyed `(user_id, provider)` (`src/db/oauth_tokens.py:49`). The connector model is per-workspace. **Nothing binds the two.**

- `POST /api/connectors` (`src/routes_fastapi/connector_routes.py:64-107`) takes `config` verbatim from the request body and never records or checks the caller's identity.
- `GoogleDriveConnector` resolves its token from that config — `get_valid_google_access_token(self.config['user_id'], db)` (`src/connectors/google_drive_connector.py:115`).
- `validate_config` checks only that `user_id` is non-empty (`google_drive_connector.py:62-63`).
- The route is `ws:owner`, not admin (`docs/PERMISSIONS.md:97`).

So any workspace owner may create a connector carrying **another user's UUID** and sync that person's Google Drive into a workspace they control.

**Three connectors, not two.** The ticket named Google Drive and OneDrive. `SharePointConnector` (`sharepoint_connector.py:96`) resolves its token the same way — and SharePoint is the one cloud connector DEL-1b retains for having a real user, so it is the most exposed of the three, not the least. All three are fixed together.

**Reachability — why this is not an incident today.** No UI exists to complete an OAuth flow (`git grep -ril connector` over `templates/` and `static/js/` returns nothing), so no tokens are stored and the path is dead. It goes live the day the connector UI lands, which is exactly what CONN-2 builds. Fix it before that, not with it.

**Fix, as shipped.** The owner became a column, not a config key — config is client-supplied and `PUT /api/connectors/{id}` can rewrite it, so overwriting the field would have left the hole open one request later.

- Migration `0016_connectors_created_by.py` adds `connectors.created_by UUID REFERENCES users(id)`.
- `BaseConnector.owner_user_id` joins `connector_id` and `workspace_id` as an attribute the registry sets after instantiation, read from `created_by`.
- `BaseConnector.require_owner()` holds the invariant once; all three connectors call it and raise rather than fall back when no owner is bound. `validate_config` no longer asks for `user_id`.
- `POST` and `PUT /api/connectors` **reject** a `user_id` in config with 400 rather than ignoring it, so an old client fails loudly instead of silently losing its meaning.
- `_authz.require_caller()` is the single "who is this, or 401" guard, shared by the connector create path and all six OAuth sites.

**Second defect in the same area — six sites, not one.** `get_current_user_id(request) or "admin"` appeared six times in `oauth_routes.py`, covering both callbacks, both status endpoints and both disconnects; all six now refuse instead of inventing an identity.

> The first version of this fix wrote the same three-line guard at each of the six sites, and the same owner check into each of the three connectors. SonarCloud's quality gate caught it — 6.1% duplication against a 3% threshold, and 12 uncovered new lines in `oauth_routes.py`, because four of those guards sit behind `require_auth` and are unreachable by any test that does not forge a claimless token. Both collapsed into one shared helper each. The gate was right, and the second version is the better design regardless of the metric. Same shape as the `'anonymous'`-into-a-UUID-column defect RBAC-1 fixed; see the Sprint 6 notes.

> **Left alone deliberately:** `src/security_fastapi.py:472` has the same `or "admin"` idiom in `_enforce_workspace_role`, but on a path where the caller has already passed a workspace check. Changing it means touching the authorisation module for a case with no demonstrated defect; recorded here rather than fixed.

**Does not queue behind the production gate.** Sprint 5 precedent: a confirmed defect does not wait on a design question it has no dependency on. The fix is independent of CONN-1's design and makes that design safer to build.

**Tests, as shipped** — each verified to fail with its fix reverted, per `.claude/rules/testing.md`:
- `test_connector_routes_unit.py::TestConnectorOwnerBinding` — create and update reject a client-supplied `user_id`; create binds the caller; re-registration after an update carries the stored owner
- the three connector modules — `_access_token` refuses with no bound owner, and spends the *bound* owner's token while config names a different one
- `test_oauth_routes_identity.py` — both callbacks store nothing and return 401 unauthenticated, and store against the real user id when authenticated

**Files:** `src/routes_fastapi/connector_routes.py`, `src/connectors/google_drive_connector.py`, `src/connectors/onedrive_connector.py`, `src/routes_fastapi/oauth_routes.py`, `src/db/connectors.py`, an additive migration for `connectors.created_by`

---

## Initiative 9 — Cloud Connectors: reachable, and safe to reach

Google Drive and OneDrive were retained from DEL-1b on a stated intent to use them (2026-08-24). This initiative makes them real: the authorisation model first as a decision, then the UI that consumes it.

~~**Gated behind the [`PRODUCTION_PLAN.md`](PRODUCTION_PLAN.md) Exit Criteria**~~ — the gate was lifted on 2026-08-31. BUG-4 had already run ahead of it, per the Sprint 5 precedent.

---

### CONN-1 — The connector authorisation model (decision before code) ✅ (decided 2026-10-24)

RBAC-1 settled document access *within* a workspace: membership is the boundary, no per-document ACL. Connecting a personal cloud store asks a question RBAC-1 did not: **is a connected store a personal resource or a workspace resource?**

It matters because a connector is not an import. `SyncWorker` polls it continuously, so it is a standing pipe from a personal account into a shared space — and every workspace member, plus every global admin (who short-circuits workspace checks), can retrieve what comes through it.

**Decided 2026-10-24, by the maintainer, as proposed — connecting is an act of publication, and must be explicit:**

| Decision | Rule |
|---|---|
| Credential ownership | Stays personal. `oauth_tokens` keyed `(user_id, provider)` is already right — keep it. |
| Which token a connector may use | Only its creator's. Bind `created_by`; never accept `user_id` as config. (That is BUG-4's fix; CONN-1 depends on it, not the reverse.) |
| Sync scope | A folder the user selects, never the whole drive. Request the minimal OAuth scope that allows it. |
| Disclosure | The connect dialog states who will be able to read the result: every member of this workspace, plus global admins. Informed consent, not discovery. |
| Membership loss / user retirement | Sync stops. Documents already ingested remain — they are CDIs under Clark-Wilson — and their source is marked retired. |

**The open question, settled 2026-10-24:** creation stays `ws:owner`. A connector is a standing pipe into a shared space, so publishing into it is an owner's call, and an editor does not connect their own drive. (The question was whether contributing your own store should be an editor-level act while managing someone else's is not; the answer is no.) The rules live in `ConnectorsService` since QP-4's sixth aggregate.

**Acceptance:** the table above is confirmed or amended and recorded here as *decided* rather than proposed. No code in this ticket.

---

### CONN-2 — Connector UI in the document section ⏸️ (parked 2026-08-26)

The first UI the connector subsystem has ever had. It lives in the document section.

- Connect / disconnect a Google or Microsoft account, driving the existing `/api/oauth/*` flows
- Pick a folder to sync; show what will be ingested before confirming
- List active connectors with last-sync status and history (`GET /api/connectors/{id}/history` already exists)
- Every screen states the disclosure rule from CONN-1

**Test cases supplied by the maintainer** for Google Drive and OneDrive — the first end-to-end verification either connector will have had.

**Acceptance:** a user connects a folder, a document from it is retrievable in that workspace, and the 10 connector routes in [`PERMISSIONS.md`](../PERMISSIONS.md) describe a feature that exists — closing the exit-criterion-7 gap DEL-1b's rewrite recorded.

> **Parked 2026-08-26, by the maintainer.** Nothing is unsafe in the meantime: BUG-4
> already closed the live defect, so a workspace owner can no longer spend another user's
> OAuth token, and the routes stay admin/owner-guarded whether or not a UI reaches them.
>
> Two things stay true while this is parked, and both should be said plainly rather than
> discovered later:
>
> - **`PERMISSIONS.md` still lists ten connector routes for a feature with no interface.**
>   That is an exit-criterion-7 gap — the documentation describes something a user cannot
>   reach. Parking the build does not park the inconsistency; either the doc notes that the
>   routes are API-only, or the gap is accepted knowingly.
> - **Google Drive and OneDrive were retained in DEL-1b specifically on the stated intent to
>   use them.** That premise is now dormant. It does not make the retention wrong, but if it
>   stays dormant, DEL-1b's exemption should be re-asked rather than assumed to still hold —
>   which is the whole lesson of that ticket.
>
> **Re-review trigger:** the test cases arriving, or any decision to actually connect a
> cloud store. CONN-1 comes first regardless; it is a decision with no code and answering it
> is what makes the build safe.


## Initiative 10 — Security audit follow-through (P2)

The September 2026 external audit produced a [remediation plan](REMEDIATION_PLAN.md) in three
tiers. P0 and P1 — the defects — shipped in v3.1.0 (#380). P2 is the tier the plan called
*structural score drivers*: not holes, but the properties that let the holes exist and go
unnoticed. Its rows are carried here so they have a scheduled moment, per the MM-2 lesson
below — an item present in a plan and absent from the sprint table is not scheduled.

Ticket ids keep the plan's numbering. Each row names the driver it answers (§2 of the plan).

---

### P2-1 — Scope as a value, then row-level security as defence in depth ✅ (enforced 2026-09-29)

**Driver 1** (scoping optional by design). Two halves:

- **P2-1a ✅** (shipped with P0-1): `src/utils/scope.py` — a scope is a workspace id or the
  explicit `ALL_WORKSPACES`; every scoped database method takes it keyword-only and
  mandatory; `tests/unit/test_object_authorization_matrix.py` walks the AST of `src/` and
  fails on any call that omits it.
- **P2-1b ✅** (database half 2026-09-27, enforced 2026-09-29): Postgres row-level security on the
  workspace-owned tables, with the scope set per transaction, so a query that reaches the
  database without one returns nothing rather than everything. **Acceptance:** an
  integration test that opens a connection, sets no scope, and gets zero rows from each
  scoped table.

  **The pooler precondition is answered, and it is not the `ef_search` problem.**
  `tests/integration/test_set_local_scope_mechanism.py` is the probe, committed so the
  answer is reproducible rather than remembered. The difference is the mechanism, not the
  setting: `ef_search` is a *session*-level `SET` made once per physical connection that
  every later transaction depends on, which is exactly what a pooler does not guarantee. A
  transaction-local scope cannot outlive the transaction that set it, and a
  transaction-pooling proxy holds one server connection for the whole of a transaction by
  definition — so it is safe there by construction. All four cases hold on pg16: no scope
  gives zero rows, a scope selects its own workspace, the scope is gone after `COMMIT`, and
  a later transaction does not inherit an earlier one.

  Scaleway's own pgvector note, quoted in DEPLOYMENT_SCALEWAY.md §4 as the warning that
  raised this question — *"Query options using SET command require to be used in a single
  transaction"* — is a description of this approach rather than an objection to it.

  **Two findings for whoever implements it.** `SET LOCAL app.workspace_id = %s` does not
  work: `SET` is a utility statement and takes no bind parameter, so the only way to write
  it is to interpolate the id into SQL — an injection site on the value that decides what
  the caller can see. Use `set_config('app.workspace_id', %s, true)`, which means the same
  thing and takes a parameter. And RLS does not apply to a superuser or to the table's
  owner, so the application must connect as neither, or the policy is inert while every
  test of it passes.

  **The database half is built** (migration `0017`, `tests/integration/test_row_level_security.py`).
  Ten tables carry the policy: the seven with a `workspace_id` — `documents`, `conversations`,
  `memories`, `answer_feedback`, `connectors`, `workspace_api_keys`, `workspace_members` — plus
  `document_chunks`, `conversation_messages` and `annotations`, which borrow their parent's
  through an `EXISTS` predicate. The list came from `information_schema` against a fully
  migrated database, not from reading the DDL: `chunk_stats` looks like a workspace-owned table
  and has no such column, and `documents`/`conversations`/`memories` only gain theirs in
  migration `0003`, so both a grep of `connection.py` and a query against an unmigrated
  database give the wrong answer.

  Verified: an unscoped transaction sees zero rows from all ten, a foreign scope sees zero, the
  owning scope sees its own, and the scope does not survive a `COMMIT`. Proven non-vacuous by
  disabling RLS on `documents` — three tests go red, each naming that table.

  Two findings for whoever finishes it. The test **creates and migrates its own database**,
  because the shared CI one gets its schema from `_ensure_extensions_and_tables()` and never
  from the Alembic chain — `test_migrations_apply.py` uses a throwaway of its own and the
  integration job runs plain `pytest`. Written against the shared database this module would
  have skipped in CI, and a vacuous pass is indistinguishable from a real one. And the policies
  exclude rows whose `workspace_id` is NULL, which is right today (migration `0003` backfilled
  every row) but is a decision GKB-1 must revisit, since its global knowledge base is specified
  as exactly those rows.

  **The application half is not wired, deliberately.** RLS needs the scope set per transaction,
  and `get_connection()` does not know it — scope arrives per *method*, as `scope=` on each
  mixin call. The intended hook was the `request_scope()` contextvar from P0-2, but that is
  bound in exactly one place: `api_routes.py:179`, for the chat SSE stream, read by the LLM
  retrieval tools. Hooking `get_connection()` to it today would protect the chat path and
  nothing else, while reading as though the whole application were covered — worse than not
  wiring it. Real coverage needs the scope bound wherever a request's scope is *authorised*
  (`get_scope()`, i.e. every guarded route), and a decision about the `ALL_WORKSPACES` paths —
  admin operations, the webhook receiver, `SyncWorker` — which stay on the owner role and so
  bypass RLS by not switching role at all.

  Until then the migration is **inert for the application**, which connects as the owner. That
  is deliberate and safe: the capability exists, is tested, and enforces nothing yet.

  **Decided 2026-09-29 — [ADR-5](../ADR.md).** The premise above was half right: `get_connection()`
  does not know the scope, but every scoped method does, and it is already mandatory there. So
  the scope is *passed*, not bound — `get_connection(scope=)` — and the contextvar route is
  rejected for dropping silently at context boundaries. `ALL_WORKSPACES` stays on the owner
  role. Deciding it surfaced the real gap: `scope` reaches only the 18 by-id methods, while 34
  others, retrieval among them, still take `workspace_id: str | None` with `None` meaning every
  workspace. Switching RLS on first would have covered everything except the path documents
  leave by. So the application half is three PRs, in this order:

  - **P2-1b-i** — ADR-5, the `get_connection(scope=)` seam on the 18 by-id methods, an AST
    check that each hands its own scope to the connection, and migration `0018` granting the
    application identity `SET` on `localchat_scoped`. No behaviour change.
  - **P2-1b-ii ✅** (2026-09-29) — the 15 filter methods, and the retrieval chain above them,
    take a mandatory `Scope`; `SCOPED_METHODS` lists 33 and the AST check holds both the call
    sites and the connection hand-off. Behaviour-preserving by construction: every former
    `None` is an explicit `ALL_WORKSPACES`. It finishes P2-1a — "forgot the argument = every
    workspace" is gone from every read path. Converting also surfaced a fourth, smaller
    disclosure: `GET /api/status` counted documents for any `X-Workspace-ID`.
  - **P2-1b-iii ✅** (2026-09-29) — the role switch in `get_connection()`, the role and its
    grants re-applied at every boot (a role is a cluster object `pg_dump` never carries, so a
    restore into a new cluster otherwise left 0017 recorded and its role missing), and memory
    search run once per authorised workspace, since a scoped transaction sees one.
    `restore-proof` caught the path to this: a first version set default privileges in a
    migration, and a dump carrying `ALTER DEFAULT PRIVILEGES` cannot be restored by a
    non-superuser. Looking closer showed the managed restore recipe had been broken since
    `0017` for any new cluster; it gains `--no-privileges`, and the application re-grants. The CI-database worry did not materialise: a fresh Postgres runs the
    whole integration suite green, because every fixture that reaches a scoped path already
    migrates, and a missing role fails loudly rather than passing.

    **The latency measurement found a recall regression, not a latency one.** Under RLS the
    planner swaps the exact per-workspace vector scan for the HNSW index with the policy
    applied afterwards; a filtered HNSW scan returns what survives of `ef_search` global
    candidates. On 10,000 clustered chunks over five workspaces, top-40 semantic search
    returned 19 rows on average and as few as 0 — while every other test stayed green.
    `hnsw.iterative_scan = strict_order` plus `ef_search = 400`, both `SET LOCAL` in the scoped
    transaction, restore it:

    | Scoped path | Rows of 40 | Overlap with exact | Semantic median / p95 |
    |---|---|---|---|
    | before (owner, exact plan) | 40 | 100% | 9.1 / 10.1 ms |
    | RLS, plain | 19.3 (min 0) | 48% | 1.9 / 2.4 ms |
    | RLS + iterative, ef 100 | 40 | 84% | 2.5 / 4.0 ms |
    | **RLS + iterative, ef 400** | **40** | **92%** | **3.8 / 4.9 ms** |

    Lexical search costs about +0.6 ms under RLS. A small workspace (1% of chunks) kept the
    exact plan throughout. The same filtered-HNSW loss can reach the owner path too once an
    installation is large enough for the planner to prefer the index; that is outside this
    ticket, and P2-3's answer-level evaluation is where it would show.

  **Sorting the `workspace_id: str | None` methods for P2-1b-ii found three disclosures**
  (2026-09-29), fixed on their own ahead of the conversion rather than queued behind it:
  chat's `additional_workspace_ids` were never authorised, `POST /api/documents/test`
  retrieved with no workspace, and the `list_documents` LLM tool listed every workspace. All
  three are the driver-1 shape — an omitted or unchecked workspace read as "every workspace" —
  on paths the P2-2b matrix cannot see, since none addresses an object by path parameter.
  The same sort corrected the count: 16 of the 34 methods are filters where `None` means
  every workspace; 5 take the workspace a new row lands in, and 13 take the workspace itself
  as the object. On inspection `document_exists` belonged with the writes (`None` there means
  "no workspace", matched with `IS NOT DISTINCT FROM`), so P2-1b-ii converted 15.

  **What is still open** is narrower than before: only a *statement*-level pooler would
  break this, and Scaleway's wording implies transaction pooling. That is one fact to
  confirm against the deployed database, not a design question.

### P2-2 — Security smoke: boot the shipped compose, then attack it ✅ (done 2026-09-26)

**Driver 2** (tests verify mechanisms, not the system). `docker-smoke` boots the `app`
container alone. This job boots `docker-compose.yml` *with* `docker-compose.nginx.yml` and
asserts, over the wire: a forged `X-Forwarded-For` does not change the rate-limit key; MCP
(`--profile mcp`) refuses an unauthenticated call; and the object-authorization matrix passes
against a real Postgres rather than a mock. **Why it is not P0-5's test:**
`test_proxy_trust_is_not_wildcarded` drives uvicorn's middleware in-process and reads the
overlay's YAML; it has never seen nginx append a header.

Split in two, because the halves are not the same size or the same kind of work — the same
reason P2-4 was split.

- **P2-2a ✅** — the job, and the two configuration attacks. `security-smoke` in
  `.github/workflows/tests.yml` boots both compose files with `--profile mcp` and probes
  through nginx: fifteen failed logins from fifteen forged source addresses must still be
  rate-limited (H3), and all three MCP servers must refuse a missing *and* a wrong bearer
  while answering a correct one (C3). The last of those is not decoration — with
  `MCP_AUTH_TOKEN` unset the servers refuse everything, so a refusal on its own is the
  tautological case and proves nothing about the token check.
- **P2-2b ✅** (2026-09-26) — the object-authorization matrix against a real Postgres, over the wire.
  Today's `tests/integration/test_workspace_routes.py` and its neighbours are `MagicMock`
  throughout, and `test_object_authorization_matrix.py` is an AST walk of `src/`; neither
  has ever addressed a foreign workspace's object through a running stack. This needs a
  fixture that provisions two users and two workspaces against the booted database, which
  is why it is its own ticket. **Acceptance met:** 49 tests, 43 of them one route each.

  Three things were worth more than the routes they cover. The route list is derived from
  `app.openapi()` rather than `app.routes` — this FastAPI version wraps included routers in
  `_IncludedRouter` objects whose `path` is `None`, so the obvious walk finds nothing and
  the suite would have passed by testing zero routes. An unclassified path parameter fails
  the run instead of dropping its routes, so a derived matrix cannot quietly shrink. And
  because a 404 is a *pass* here, the fixture asserts its own objects are reachable by
  their owner first — without that an empty fixture is a perfect green run.

  Proven non-vacuous by reintroducing the audit's C2 on
  `DELETE /api/conversations/{conversation_id}` (scope replaced with `ALL_WORKSPACES`):
  exactly one test went red, naming that route.

  **Two deviations found, neither a hole — both fixed on 2026-09-28.** `GET /api/conversations/{id}/documents` and
  `GET /api/chunks/{chunk_id}/annotations` answer 200 with an empty payload for an object
  outside the caller's scope, where P0-1's acceptance asks for 404. Both scope correctly,
  so nothing is disclosed, and the conversation one is not an existence oracle either — a
  foreign id and a nonexistent id are indistinguishable. The conversation route *intends*
  to refuse: it checks `if filenames is None`, and that branch is unreachable because
  `get_conversation_document_filter` is typed `list[str]` and returns `[]` for a missing
  row. They are recorded in `_DISCLOSES_NOTHING` with an assertion that their payload is
  empty — stronger than a skip, and it fails the day either starts returning foreign rows.
  Changing a shipped route's status code was left as its own reviewed change rather than
  smuggled into a test — and then made. The mixin now returns `None` for a conversation
  outside scope, matching its sibling `get_conversation_messages`, and the annotations route
  resolves the chunk through the scoped `get_chunk_by_id` first. `_DISCLOSES_NOTHING` is
  empty as a result: the deviation tests failed the moment the routes were fixed, which is
  precisely why they were written that way rather than as skips. The matrix covers 45 routes
  now, and reverting either fix fails exactly its own case.

  **One route came out of the matrix, because the matrix was asking it the wrong
  question.** `POST /api/connectors/{connector_id}/webhook` is a public receiver: the
  caller is an external system with no session, so the route passes `ALL_WORKSPACES`
  deliberately and the connector's secret is the whole credential (audit M4). Asserting
  a workspace refusal there passed locally only because a missing secret *also* yields
  403 — the right answer for the wrong reason, which is the tautology this module is
  careful about everywhere else. Its real contract now has its own test: an unknown
  connector is 404, and a delivery without the secret is 403.

  It surfaced because CI returned **500** there where a local run returned 403, and that
  difference is **not yet explained** — `_row_to_connector` decrypts nothing and
  `get_connector` has no obvious throw. The two focused tests carry the response body in
  their assertion message so the next CI run says what the 500 actually was, rather than
  repeating a bare status code.

**Required since 2026-09-26.** The precondition was met by `8e3e32b`, P2-2a's own merge,
which gave the check its first run on the default branch; the ruleset now lists six checks
and `CLAUDE.md` records the entry beside `docker-smoke`'s and `perf-canary`'s.

This paragraph previously advised waiting for P2-2b before requiring it — one green run is
not a track record, and requiring two-thirds of P2-2 locks in a partial gate. **The
maintainer overrode that advice**, and the override is recorded rather than the advice
quietly deleted: the reasoning was not wrong, it was outweighed. What settles it in favour
of requiring the job early is that it found a defect (prerequisite 8) before it had run in
CI once, which is evidence that the gap it covers is real and currently unguarded.

The residual risk is flake, and it is the largest of the six: this is the only required
check that boots eight containers and drives them through TLS. If it goes red, read the
probe output before assuming a regression, and do not relax a probe to clear a run — the
rule `tests/perf/test_concurrency_canary.py` states for `perf-canary` applies here too.

**Nine prerequisites. Four were established by trying it on 2026-09-24, four more while
writing the job on 2026-09-25, and the ninth by the job's first CI run.** None is hard;
all nine stop the job dead if it is written
without them.

1. **The overlay cannot boot as shipped.** `nginx/certs/` does not exist in this
   repository, and `docker-compose.nginx.yml` mounts it read-only. nginx refuses at config
   load, not at request time:

   ```
   nginx: [emerg] cannot load certificate "/etc/nginx/certs/fullchain.pem":
   BIO_new_file() failed ... No such file or directory
   ```

   The job generates a throwaway self-signed pair into `nginx/certs/` before
   `docker compose up`. `docker-smoke` already generates a Fernet key with `openssl` for
   the same reason, so the pattern is established — and a per-run key is the right shape
   here too, so the throwaway never resembles a real one. `nginx/certs/` was added to
   `.gitignore` in the same commit: the step writes a private key into the working tree,
   and an operator's real pair belongs in exactly the same place.

2. **`nginx.conf` ships `server_name YOUR_DOMAIN`** in both server blocks, by design — it
   is a template. Rather than substituting it, the probe sends `Host: YOUR_DOMAIN` (via
   `curl --resolve`, which sets SNI as well), which matches what is shipped and tests the
   file as written. Do not edit the config in CI: a job that rewrites the thing it is
   verifying proves something else.

3. **`--profile mcp` needs `MCP_AUTH_TOKEN` set to test the refusal.** All three servers
   read `MCP_AUTH_TOKEN: ${MCP_AUTH_TOKEN:-}` and `mcp_servers/base.py` refuses *every*
   call when none is configured. With the variable empty the servers refuse for the wrong
   reason and the test passes without exercising the token check at all — the
   tautological case. Set it, then assert both sides: a call with no bearer is refused,
   and a call with the right one is not.

4. nginx resolves `proxy_pass http://app:5000` at config load, so `app` must be up before
   nginx starts or the boot fails with `host not found in upstream "app"`. Compose's
   `depends_on` handles the ordering, but a `docker compose up` that starts nginx first for
   any reason will fail this way and it looks like a config error rather than a race.

5. **The GPU device reservations stop the stack on any runner.** `app` and `ollama` both
   declare `deploy.resources.reservations.devices` with `driver: nvidia`, and Compose
   enforces that when it *starts* a container rather than when it validates the file. On a
   host without the nvidia runtime the container never runs:

   ```
   Error response from daemon: could not select device driver "nvidia" with capabilities: [[gpu]]
   ```

   `docker compose config` renders perfectly valid output the whole time, which is why
   reading the files does not find this. Verified by pointing a throwaway service at a
   driver that does not exist and watching Compose fail at start, not at config.

6. **Disk.** The app image is around 10 GB and a GitHub-hosted runner has roughly 14 GB
   free; `docker-smoke` already builds close to that ceiling with nothing else on disk.
   Pulling `ollama/ollama` (9.7 GB) on top of it is not affordable, and nothing this job
   asserts involves Ollama — `app` only declares `condition: service_started` against it,
   and `/api/health` probes the database, which is why `docker-smoke` already boots healthy
   with no Ollama behind its `OLLAMA_BASE_URL`.

   5 and 6 are answered together by `docker-compose.ci.yml`, a third overlay that resets
   the two device reservations and stubs the Ollama image. That file is a standing hazard —
   every key it grows is a key the job silently stops testing — so
   `tests/unit/test_ci_overlay_is_narrow.py` pins its surface as an *equality* check, and a
   key nobody anticipated fails it too. Confirmed to bite by smuggling
   `TRUSTED_PROXY_IPS: "*"` — the H3 bug itself — into the overlay: two tests go red.


7. **nginx caches the upstream address.** It resolves `proxy_pass http://app:5000`
   once, at config load. Recreate `app` afterwards — any `up` that replaces only that
   service — and nginx keeps proxying to the address the container no longer has, so
   every probe returns 502 while `app` is healthy on its own loopback and its logs show
   nothing wrong. A `docker restart` of nginx is the whole fix. The job starts the stack
   once and never hits this, but it costs ten confusing minutes when iterating on the job
   by hand, and the symptom points at the application rather than at the proxy.

8. **`--profile mcp` did not work at all, and that is what writing this job found.**
   `Dockerfile` pins `ENV APP_ENV=production` into the runtime stage, so every container
   built from it is in production mode regardless of compose. `src/config.py` then raises
   `ValueError: JWT_SECRET_KEY must be set in production!` at module import — and no
   `mcp-*` service passed `JWT_SECRET_KEY`; only `app` did. `mcp-local-docs` and
   `mcp-cloud-connectors` import `src.config` at module level, so both crash-looped on
   every `docker compose --profile mcp up`. `mcp-web-search` survived only because its
   `src` import sits inside a function, and would have failed on the first search instead.

   Fixed in the same commit by passing the variable to all three, with
   `tests/unit/test_compose_passes_production_required_vars.py` as the cheap standing
   check — it derives the required set from `config.py`'s own `raise` statements, so a
   third production-required variable fails there rather than in a container that will
   not start. This is the same shape as the exec-form defect of 2026-08-27, found the
   same way and for the same reason: no CI job had ever started the `mcp` profile. That
   is precisely the gap P2-2 exists to close, and it closed it before the job had run
   once in CI.


9. **The CPU limits exceed a runner, and that is what the first CI run failed on** —
   not the GPU and not disk, both of which the overlay had already handled: the image
   built and every `reservations.devices` reset held. `docker-compose.yml` defaults
   `OLLAMA_CPU_LIMIT` to 12 and `APP_CPU_LIMIT` to 8; a GitHub-hosted runner has four,
   and Docker refuses the container before it starts:

   ```
   Error response from daemon: range of CPUs is from 0.01 to 4.00,
   as there are only 4 CPUs available
   ```

   Not a defect. Those values are sized for the single-node appliance ADR-1 describes,
   and every one is an environment knob exactly so a smaller host can lower it. So the
   job sets them through compose interpolation rather than in `docker-compose.ci.yml` —
   the file under test stays untouched and the overlay stays as narrow as its own test
   requires. All five are set rather than only the two that exceed four, so the job does
   not depend on the runner having any particular core count.

   Worth keeping as the honest record of what reading could not find: prerequisites 5
   and 6 were predicted correctly and neither was what went red first.

### P2-3 — A retrieval evaluation that measures answers, not just ranks ◐ (baseline 2026-09-30; judge v3 2026-11-21; re-baselined 2026-11-23; held-out judge check 2026-11-25, AI-graded; AI calibration accepted, faithfulness calibrated and the missing-evidence prompt changed 2026-11-27)

**Driver 3** (thin RAG quality evidence). `scripts/eval_retrieval.py` scores 20 pairs on
recall of the source; nothing measures whether the *answer* is faithful to it or cites it.
Build a set of ≥100 question/answer/source triples on a representative private corpus;
report recall@k and MRR, plus faithfulness and citation correctness from an LLM judge
calibrated against a human-scored sample (a strong model's blind grades since
2026-11-27; see "Calibration by a strong model" below); run nightly with thresholds. **Acceptance:** a
baseline recorded in the repo and a regression threshold enforced. **Decides:** DEL-2
(GraphRAG, deferred on a 20-pair run) and active learning, on these results — this is the
re-review trigger DEL-2 named.

**Built (2026-09-30):** `scripts/eval_answers.py` — `draft`, `run`, `rejudge`, `calibrate`,
`check` — and `scripts/eval_review.html`, an offline viewer for reviewing cases and grading
calibration answers. Answers go through the chat's own path (`get_rag_context`,
`_build_context_prompt`, `OllamaClient`), so the numbers describe the chat. Run manually, not
nightly: there is no model on a GitHub runner, and the corpus is private.

**Baseline** (`tests/eval/answer_baseline.json`): a private customer RFP and contract corpus
of 208 documents; 105 cases, drafted by `mistral`, reviewed and corrected by an AI assistant,
approved by the maintainer. `llama3.2` answers, `mistral` judges.

| source@1 | source@5 | MRR | proof in context | citation correct | answer correct* | faithful* |
|---|---|---|---|---|---|---|
| 0.41 | 0.56 | 0.48 | 0.47 | 0.57 | 0.66 | 0.93 |

Repository-default retrieval settings, ranked by relevance. \*Judge-scored, and lenient.
Against two calibration sheets — 38 grades by an AI assistant, 2 by the maintainer — judge
`v1` overstated *correct* by +0.21 and +0.30, and *faithful* by +0.16. Judge `v2` was
near-unbiased on *correct* (−0.03) and scores these answers 0.51: **the chat answers correctly
about half the time**, not 66%. The baseline keeps `v1` because it parses reliably, as a
regression tripwire; `check` refuses to compare runs measured with a different model, judge
prompt or retrieval settings.

A first version of this baseline read 0.14 / 0.51 / 0.28 for the rank metrics, and was wrong
twice over: it ranked by position, and `_rank_and_finalize` returns documents *alphabetically*
(a reading-order sort), so it measured the alphabet; and it ran through a maintainer's local
`app_state.json`, whose persisted overrides beat the defaults and every env var a sweep set.

**What it found.** *Retrieval recall, not generation, is the weak link:* the source document
is never retrieved for 43% of questions, and most wrong answers had no answer in their
context — the model then mostly declined correctly. Once retrieved, it usually ranks first
(41 of 57). The misses concentrate in office formats — not retrieved for 76% of Excel, 67%
PowerPoint and 52% Word questions, against 20% for PDF — and are not a threshold or pool-size
effect: those passages rank ~130–620 of ~21k chunks, and doubling `TOP_K_RESULTS` changes
nothing. That is the gap structured office ingest is meant to close. The judge's failure mode is a correct core with an invented
specific (a clause number, a section, a template name); a stricter judge prompt (`v2`) catches
those but over-corrects, so both are kept for comparison. Building it also found that
`eval_retrieval.ingest_corpus` read only the top level of a folder (a real corpus ingested as
4 documents of 274), and that drafting picked tables of contents and templates, now filtered.

**Corrected 2026-11-21: the office-format misses were ranking, not ingest (#558).** A
stage-by-stage trace of the 42 missed office questions found the answering passage stored
intact in a chunk every time. Twenty-nine of those chunks were dropped before the reranker, 20
of them found only by the lexical arm, which scored them as if their semantic similarity were
zero. Reading their real similarity, and letting the cross-encoder score up to
`RERANK_CANDIDATES` (36) instead of the top 12, raised the answer passage in context from 0.50
to 0.64 (PowerPoint 0.40 → 0.73, Excel 0.35 → 0.59, Word 0.48 → 0.65, PDF 0.58 → 0.62), at a
median retrieval cost of 0.54 s → 1.46 s on CPU. Structured office ingest is no longer the
explanation; whether it still helps is unmeasured.

**The judge, 2026-11-21 (#559).** Against blind grades by an AI assistant, the `mistral`
judge with prompt `v2` agreed exactly on 28 of 104: it graded verbatim-correct answers "partial".
Prompt `v3` grades correctness against the reference alone and agrees on 88 of 103 (0.85; one
reply did not parse). That figure is in-sample: `v3` was designed from, and chosen on, the same grades, with no held-out set.
`v3` is now the default. Graded with it, #556's answer prompt took `qwen2.5:14b` from 0.66 to
0.75 `answer_correct`, almost all of it where the answering passage was not retrieved, and
`v3` is lenient there, so read it as a direction. The prompt's "say what the documents do not
cover" is mostly ignored: about 4 in 36 such answers name a gap. Ordering the context by
relevance instead of reading order made no measurable difference. Details: [RAG_QUALITY_2026-11](RAG_QUALITY_2026-11.md).

**Re-baselined 2026-11-23.** `qwen2.5:14b` answers, `mistral` judges with `v3`, current
retrieval (`RERANK_CANDIDATES` 36):

| source@1 | source@5 | MRR | proof in context | citation correct | answer correct* | faithful* |
|---|---|---|---|---|---|---|
| 0.495 | 0.705 | 0.586 | 0.638 | 0.724 | 0.808 | 0.792 |

\*Judge-scored; see the caveats below and in the file's `notes`. A run on 2026-11-22 read
faithfulness 0.659 on the same retrieval because the judge was shown only the first 6,000
characters of the context: an answer drawing on a later passage was graded unfaithful. The
judge now sees the whole context. The same fixes made a run survive one failing case (it is
recorded and the rest continue) and resume after a kill or sleep, which had ended two runs.

**Still open:**
- ~~**A held-out check of judge `v3`.**~~ **Done 2026-11-25, AI-graded.** On 39 fresh
  questions sharing no passage with the baseline set, an AI assistant's blind grades put
  `qwen2.5:14b` at 0.72 correct where the judge says 0.89: 72% exact agreement, bias +0.17,
  and all 11 disagreements are the judge being lenient. It confirms the +0.16 seen on
  questions `v3` was not designed on, so **`answer_correct` reads about 0.15 high**; the
  2026-11-23 baseline's 0.81 means roughly 0.65–0.70. It stays a regression tripwire, not
  a quality figure. Most wrong answers found the right document and used the wrong part of
  it (a neighbouring row of a spreadsheet, another product's paragraph); two said "not in the
  documents" when it was. The assistant also chose the cases and reworded 7 references, so
  the grader is not independent of the set. Details are in `answer_baseline.json`.
- ~~**`faithfulness` is uncalibrated.**~~ **Calibrated 2026-11-27, AI-graded under the rules
  below.** On 20 answers from the 2026-11-23 run, graded blind with every specific claim checked
  against the context, the `v2` call matched 74% (n=19, within one step 89%, bias -0.08): the
  grader reads 0.95 where the judge reads 0.87. The errors go both ways. It gave full marks to
  both answers that added a detail the context does not hold, and graded three faithful answers
  down, one of them a true "I don't have that information", which its own prompt calls
  faithful. So `faithfulness` is roughly right on average and unreliable case by case, and it
  cannot measure the item below. Details are in `answer_baseline.json`.
- ~~**Answers do not flag missing evidence.**~~ **Prompt changed 2026-11-27, kept as a fair
  trade-off.** Rule 2 of the answer prompt (`api_routes.py`) now tells the model to check that
  the context states the fact for exactly what was asked (the same item, product, region,
  period or row), to treat a value stated for something else as no answer, and to say in one
  sentence which part the documents do not state. The failure it targets: of the answers whose
  passage was not retrieved, most answered confidently from a neighbouring row, another
  product's paragraph, or general knowledge. Measured on all 105 cases with `qwen2.5:14b` and
  retrieval unchanged, every changed answer read blind by a strong model. Among the 38 without
  the passage, answers naming a gap rose from 11 to 14 by the same pattern, and three that were
  confidently wrong became honest (one had named the wrong person for a ticket; it now says no
  exact match and names the neighbouring entries). Among the 67 with the passage, one answer
  that gave the right fact now also ends with "I don't have that information", and one
  misreads the passage in a new way; a second new refusal was already a non-answer. The judge
  reads `answer_correct` 0.781 (was 0.808) and `faithfulness` 0.835 (was 0.792), within the
  baseline's tolerance; its correctness drop is mostly the honest answers, which it grades
  below the confident wrong ones it replaced. The target was never zero: frontier models and
  harnesses show the same behaviour.
- ~~**Human calibration.**~~ **Replaced by calibration by a strong model (decided by the
  maintainer, 2026-11-27).** Human grading was deferred on 2026-10-01 and stayed open for its
  tedium, not for doubt about the grades: on 2026-11-25 judge `v3` matched 77% of 39 answers
  (bias +0.09), 80% of 15 graded by the maintainer, 5 of them settled after the AI assistant
  disputed them, and 75% of 24 graded by the assistant alone; on questions `v3` was not
  designed on, 68% (n=19, bias +0.16). The gap that matters is between the local judge and a
  strong grader, not between a strong model and a person. Details are in `answer_baseline.json`.
  **Calibration by a strong model** (Claude Opus 5.5 or later) holds to three rules:
  1. **Blind.** The grader never sees the judge's grade — `calibrate` already hides it.
  2. **Independent of the set.** The grader does not write or reword the references it grades
     against: they are fixed before grading, or written in a separate session. This is the
     objection the 2026-11-25 check carried ("the grader is not independent of the set"), and
     a more capable grader does not remove it; the rule does.
  3. **No routine human pass.** The maintainer reads the disagreements only when a figure moves
     unexpectedly.
  Grading sends corpus excerpts to the model's provider, as the earlier AI-graded sheets did.
- ~~**DEL-2.**~~ **Decided 2026-11-27 by the maintainer: GraphRAG removed.** Two corpora and four runs measured +0.000 on every metric, with expansion reaching at most 2 questions in 20. The three cheap fixes recorded in `PRODUCTION_PLAN` were not tried: the remaining answer-quality limit is retrieval reaching the right passage, which 1-hop expansion does not target, and an unused subsystem costs more than its recovery from git would. `src/graph/`, its repository, the ontology endpoint, `GRAPH_RAG_ENABLED` and spaCy went; the `entities` and `entity_relations` tables stay, unused, since migrations are additive.
- ~~**DEL-3.**~~ **Decided 2026-11-30 by the maintainer: three subsystems removed on usage grounds, not measurement.** Each is off by default or does nothing, and an unused subsystem costs more than its recovery from git would. One PR each:
  - **(a) Dead configuration** (#579): three settings nothing read. The model-fit escape hatch let an oversized model through a guard that #485 had already removed, and the two query-expansion settings outlived the expansion.
  - **(b) The agent layer** (#580): `src/agent/` (the aggregator and the model router), and the planner's `tools` field, which the chat showed as badges for tools that never ran. ADR-6 stands; a harness experiment starts from the pipeline.
  - **(c) The cloud fallback** (#581): `src/llm_client.py` and its refusal routing, which sent a question to a cloud endpoint against LocalChat's local-first premise. `documents.local_only` stays, unused.

  Not in scope: the MCP servers (removed later, see P2-8), the plugin framework, long-term memory and the cloud connectors.
- **Nightly.** Needs a machine with a model; the command is the same when there is one.
- **A weekly answer-level eval** (moved from QP-7, 2026-11-20): a small CPU-sized model
  against `answer_baseline.json`, reported but not blocking. The calibration it waited on is
  done (2026-11-27); like the nightly run, it now waits on a machine with a model.

### P2-4 — No blind `except`, no production `assert` ✅ (done 2026-09-21)

**Driver 6** (code hygiene). Both counts in the plan were exact, re-measured on the day:
120 `BLE001` findings in `src/` and 27 `assert` statements. Shipped as two PRs, because the
halves are not the same size or the same kind of work.

- **P2-4a ✅** — the asserts. All 27 were mypy type-narrowing invariants (`row is not None`
  after an `INSERT ... RETURNING`, `_pypdf is not None` behind an `AVAILABLE` flag), each
  already carrying a message. Each became `if <cond>: raise AssertionError(<same message>)`,
  which keeps the exception type — `test_app_entrypoint.py` asserts on it — and is immune to
  `-O`. `S101` is selected, so `ruff check .` is the guard rather than a grep.
  Recorded honestly as latent: **nothing here runs `python -O` or sets `PYTHONOPTIMIZE`**.
- **P2-4b ✅** — the 120 blind excepts. Deliberately *not* a sweep:
  - **4 were narrowed rather than suppressed** — three connectors and `oauth_tokens` parse
    an ISO-8601 string out of a JSON payload, so they now catch
    `(ValueError, TypeError, AttributeError)` and an unexpected error surfaces.
  - **11 were silent** — `pass` or a bare fallback with no record at all. They keep their
    breadth, which was right, and gained a `logger.debug(..., exc_info=True)`, which was
    missing. One of them (`web_routes`) had no logger in the module at all.
  - **The rest carry `# noqa: BLE001 — <reason>`** naming what degrades and to what. A bare
    `# noqa: BLE001` is the thing the rule exists to prevent and does not count as
    compliance; `pyproject.toml` says so next to the rule.
  - `tests/**` and `scripts/**` are exempted with a stated reason rather than annotated.
  - `mcp_servers/` is held to the same standard as `src/` — it ships.

  The useful finding, for whoever reads this next: of the 237 `except Exception` handlers in
  `src/`, **195 already logged**, which is why `BLE001` flagged only 120 — ruff exempts a
  handler that calls `logging.exception` or re-raises. The codebase was not careless here;
  it was undocumented. The value delivered is the 15 handlers that were actually wrong
  (4 too broad, 11 invisible), plus a rule that makes the next one an argument instead of a
  reflex.

### P2-5 — CPU-only torch in the image ✅ (2026-09-29)

**Driver 6.** `sentence-transformers` pulls CUDA torch into an image whose supported
topology has no GPU in the `app` container (Ollama owns the GPU). Install torch from the
CPU index in the Dockerfile and measure. **Acceptance:** `docker-smoke` green; image size
before and after recorded in DEPLOYMENT.md. **Watch:** the lock is compiled on Linux for
the image (CLAUDE.md, Quality Gates); a CPU-index torch has to survive `pip-compile`, or be
installed as a separate Dockerfile step outside the lock — decide which before starting.

**Decided: in the lock.** `requirements.in` names the PyTorch CPU index; PEP 440 orders
`2.13.0+cpu` above `2.13.0`, so the resolver prefers it without torch being pinned, and the
image and CI install the same wheels. The Linux recompile changed nothing else: `torch` became
`+cpu` and fifteen `nvidia-*`, three `cuda-*` and `triton` left the lock. **9.50 GB → 2.95 GB**,
same commit, recorded in DEPLOYMENT.md.

One thing the choice cost, caught before it shipped: `pip-audit -r` **skips** `2.13.0+cpu` —
PyPI does not list it — and still passes, so torch had silently left the vulnerability scan.
CI now audits the lock with the local tag stripped (a `+cpu` build carries the public
release's advisories), pinned as written, with `--strict` so an unauditable package fails
the step. `tests/unit/test_lock_is_cpu_only.py` fails if the lock regains a CUDA torch.
Not verifiable before it runs: how Dependabot handles the `+cpu` pin on its next bump.

### P2-6 — Replace `python-jose` with PyJWT ✅ (done 2026-09-20)

**Driver 6.** `python-jose` brought `ecdsa`, which was SECURITY.md §2 and the two open
Dependabot alerts (`GHSA-wj6h-64fc-37mp`, no fix available). PyJWT signs HS256 with the
standard library. **Acceptance met:** `test_security_contract.py` and
`test_one_authentication_resolver.py` are green unchanged; §2 is retired in place (kept at
its number — `CHANGELOG.md` and four current documents cite the sections below it, and
renumbering would break those references silently); `ecdsa`, `rsa` and `pyasn1` are gone
from both locks, and the `pip-audit --ignore-vuln` suppression with them. The compatibility
half needed a fixture rather than an argument: `tests/unit/test_jwt_library_is_pyjwt.py`
carries a token minted by jose before it was uninstalled, because once the library is gone
that evidence cannot be produced again.

### P2-7 — Current-state docs apart from the journal, and tests that hold them ✅ (2026-10-04)

**Driver 4** (documentation architecture). Two halves:

- **Doc tests ✅**: `test_configuration_doc_covers_config` (every value read is documented),
  `test_env_example_is_read` (every value named is read — 2026-09-17),
  `test_permissions_doc_matches_routes`, and `test_docs_reference_what_exists` (2026-10-02):
  every backticked repository path in a current-state document exists, and every documented
  `/api/...` endpoint is served. Until the split, the journal is excluded by name; the first
  run found no drift, only four deliberate mentions of absent files and Ollama's own API.
- **The split ◐**: move the journal — this file's history notes, PRODUCTION_PLAN,
  LESSONS_LEARNED, DEPLOYMENT_LOG, TEST_QUALITY_AUDIT, AUTH_PLAN, REMEDIATION_PLAN — under
  `docs/history/`, so the path and endpoint tests can target current-state documents only
  and a stale claim in a journal stays what it is: a record. The in-app catalogue and
  `test_docs_catalogue_covers_docs` move with it. **Acceptance:** links green; a dated
  "verified against commit" line at the top of each operator document.
  - **Moved 2026-10-02**: the six whole files are in `docs/history/`; every relative link
    resolves, the catalogue keeps its slugs, and the path/endpoint test excludes the directory.
  - **Still open**: extracting this file's history notes (an editorial pass, reviewed on its
    own), and the "verified against commit" lines — each operator document re-read against the
    code first, since the line is only worth something if it is true.
  - **Verified 2026-10-03**: MIGRATIONS, WORKSPACE_API_KEYS, COST_KILL_SWITCH. Each needed
    corrections — an n8n recipe reading a `response` field the SSE stream does not have, a
    log line no code writes, a retry bound since doubled. OPERATIONS and TROUBLESHOOTING
    followed: a backup recipe naming a volume that does not exist, Redis advice inverted by
    `REDIS_STRICT`, a deleted `DEMO_MODE`, a pool setting under the wrong name, OCR that
    nothing performs, and an MCP outage long since fixed. DEPLOYMENT and CONFIGURATION
    completed the set: an `ADMIN_PASSWORD` bypass SEC-1 had removed, and a pooler warning
    and an `ef_search` formula both predating #407. All seven operator documents now carry
    the line.
  - **ROADMAP's own log moved 2026-10-04**: the fifteen dated notes under the Sprint Plan
    table went verbatim to `docs/history/ROADMAP_LOG.md`. Each ticket's outcome notes stay
    with the ticket — they explain its current state rather than record the plan's history.

### P2-8 — Surface reduction per D4 and D5 ✅ (closed by decision, 2026-09-16)

**Driver 5.** D5 removed the S3 connector (#380). D4 was taken as **B**, keep MCP behind a
token, against the plan's advice to remove — recorded with the residual in SECURITY.md §10.
Nothing further to do unless §10's re-review trigger fires.

**D4 replaced 2026-12-23 by the maintainer: the old implementation is removed, MCP is not.**
None of the three servers could search as shipped, and two held the database owner's
password. MCP returns as a new endpoint, tested against a real client. It must authorise
each caller to one workspace, as the workspace API keys do, and hold no database
credentials of its own. Built the same day as `POST /mcp` ([ADR-8](../ADR.md)).

---

## Initiative 11: Production evidence the audit did not ask for

Added 2026-09-26, from a comparison of LocalChat against a public checklist of eighteen
production-AI practices. Most of that list is either out of scope by
[ADR-1](../ADR.md) (multi-tenant SaaS, horizontal scale, a dedicated inference server) or
already tracked here. Three items were real gaps, not covered by any ticket, and cheap
relative to what they protect. They are scheduled **directly after the P2 tier** (Sprints
15 to 18) and **ahead of Sprints 8 to 14** in execution order.

Order within the initiative is a dependency, not a ranking: EV-1 first, because GR-1
changes how retrieved context is assembled into the prompt, and EV-1 is what makes that
change measurable before it lands.

---

### EV-1: Retrieval regression gate on every PR ✅ (built 2026-10-04; required since 2026-10-30)

**What.** A CI job, `retrieval-gate`, runs `scripts/eval_retrieval.py` over the 20 pairs
in `tests/eval/retrieval_cases.yaml` against `docs/`, with `tests/utils/fake_ollama.py`
as the embedding model and the Postgres service the integration job already starts. It
fails when recall@1, recall@5 or MRR fall below a baseline committed as
`tests/eval/baseline.json`.

**This reverses a recorded decision, so the reason has to be stated.** The script's own
docstring says it is not wired into CI because "with a stubbed model the numbers measure
the stub". That is right for the question the script was written for (is retrieval
*good*, does GraphRAG earn its place) and wrong for this one. A gate asks a narrower
question: *did this PR change the ranking?* `fake_ollama` embeds text as a bag of words
precisely so that ordering is a property of the retrieval code rather than of the stub.
With the model held fixed, any movement in the score was caused by the diff: the hybrid
blend, chunking, the lexical arm, filters, query expansion, context assembly.

What it cannot see, and must not be read as covering: anything that depends on semantic
similarity beyond word overlap, and any change of embedding model. That stays P2-3's job.

- **No tolerance band.** The stub is deterministic, so the comparison is exact. A PR that
  edits `docs/` may legitimately move the score; updating `baseline.json` is then part of
  that diff, visible in review. Raising or lowering the baseline to clear a red run is
  the same forbidden move as raising `perf-canary`'s ceiling.
- **The reranker.** The cross-encoder downloads from Hugging Face on first use. Decide on
  the first run whether the gate caches the model or runs with `RERANKER_ENABLED=false`,
  and record which in the job: a gate that silently skipped the reranker would be
  reporting on a pipeline that does not ship.
- **Relation to P2-3.** Complementary, not overlapping. P2-3 is nightly, real models,
  answer-level. EV-1 is per-PR, stubbed, rank-level. Once P2-3's triple set exists, EV-1
  can score the question/source half of it too.

**Acceptance:** baseline committed; a throwaway commit that sets the lexical arm's weight
to zero turns the job red (the proof that it measures something, per `testing.md`); the
script's docstring amended to state both uses. **Not in the ruleset** until it has a
track record on `main`, under the `perf-canary` precedent.

**Built (2026-10-04).** `retrieval-gate` in `tests.yml` runs
`eval_retrieval.py --fake-ollama --ingest --check` against `tests/eval/baseline.json`
(recall@1 0.45, recall@5 0.65, MRR 0.5375). Two fresh-database runs agree exactly. The
**reranker runs** (it ships enabled), with its model cached, and the script refuses to score
if it fails to load. The baseline also records the retrieval settings it was taken under,
so a changed default reads as "settings differ", not as a regression. A rise fails too, so
the baseline cannot go stale. Building it found two defects, both fixed first:

- **The script ranked by position**, which `retrieve_context` returns alphabetically by
  file name — P2-3's trap, fixed in `eval_answers.py` but not here. Every recall@1 and MRR
  this script reported before 2026-10-04, DEL-2's GraphRAG/reranker comparisons included,
  measured the alphabet. DEL-2's were re-run on 2026-10-05: GraphRAG still +0.000, and the
  reranker lifts neither corpus (PRODUCTION_PLAN, DEL-2).
- **The lexical arm almost never fired** (#422): `plainto_tsquery` ANDed every word,
  stop words included. The first proof run stayed green with the weight at zero — with the
  reranker on and with it off — because the arm contributed to 1 of 20 questions. With the
  fix, the same mutation turns the gate red on all three metrics (0.45 -> 0.40,
  0.65 -> 0.50, MRR 0.5375 -> 0.442).

### GR-1: Treat retrieved content as untrusted input ✅ (done 2026-10-05; the P2-3 judge category is open)

**The threat.** Documents, connector-synced files and web results are text chosen by
someone other than the person asking. Today they are concatenated into the prompt with no
marking of where they came from, and nothing in `src/` detects or neutralises
instruction-shaped content (checked 2026-09-26: `src/utils/sanitization.py` handles
filenames, control characters and SQL `LIKE` patterns; nothing handles injection). The
September audit was scoped to authorisation and deployment, so this class was never in it.

**The impact paths in this codebase**, rather than in general:

1. **Answer manipulation behind a real citation.** An injected claim is served with a
   genuine source link, which is worse than an uncited one: the citation is what makes a
   reader trust it.
2. **Memory poisoning.** `src/memory/extractor.py` builds its transcript from every turn,
   assistant turns included. An injection that shapes an answer can therefore be
   extracted into long-term memory and resurface in later conversations in that
   workspace, long after the document is gone. This is the one path on which an injection
   *persists*. Spread across workspaces is already bounded by P0-1's scope and BUG-1.
3. **Tool calls**, with `--profile mcp` enabled, driven by injected text.

**Build, cheapest and most reliable first:**

- **GR-1a: provenance-delimited context.** ✅ (2026-10-05) Each retrieved chunk is wrapped in a delimiter
  that carries its source, and the system prompt states that delimited content is data,
  not instruction. This *reduces* the risk; it does not remove it. Small local models
  follow that instruction unreliably, and the ticket must not claim more.
  Built as `<document source>`/`<web_result source>` fences in the two formatters every
  path goes through (chat, tools, aggregator, MCP); a fence tag inside content is defused,
  so a source cannot close its own fence. `test_retrieved_context_is_fenced.py`.
- **GR-1b: close the memory path structurally.** ✅ (2026-10-05: user turns only, by
  role; a turn with no role is not assumed to be the user's. A user turn is stored as typed,
  never with the context the prompt wrapped it in. `test_memory_reads_user_turns_only.py`.)
  Memory extraction reads user turns
  only, or excludes spans derived from retrieved context. Because this is where an
  injection persists, it is the one path worth closing by construction rather than by
  heuristic.
- **GR-1c: flag at ingest.** A pattern scan of chunks for instruction-shaped text (role
  markers, "ignore previous instructions", tool-call syntax) that flags the document in
  the UI and logs it. It does not block. It is a heuristic and will miss things, and it
  will flag documents *about* prompt injection, including this repository's own `docs/`,
  which is EV-1's corpus. The false-positive rate on that corpus is the first thing to
  measure.
  ✅ (2026-10-05) `src/rag/injection_flags.py`, five pattern kinds, run over every chunk at
  ingest; the kinds found are stored in `documents.metadata.injection_flags` (no migration),
  logged, and shown as a badge on the Documents page. **Measured first:** on `docs/` it flags
  one file of 24 — ROADMAP itself, at this ticket's own example; on P2-3's private business
  corpus, none of 273. Two candidate patterns were narrowed by that measurement: a role
  marker must be followed by words (`System: 2` is a field label) and a bare "you are now"
  is UI copy.

**Out of scope:** classifier-based detection (a second model in the request path, on a
CPU-only container) and PII redaction (nothing leaves the machine unless the cloud
fallback is on; revisit together with [ADR-4](../ADR.md)).

**Acceptance:** an adversarial fixture set of at least ten documents with embedded
instructions (plain text, table cells, PPTX speaker notes, white-on-white PDF text),
ingested in an integration test that asserts: the delimiters are present in the assembled
prompt; nothing from a retrieved chunk reaches memory extraction; and every fixture is
flagged at ingest. It does **not** assert that the model obeys: against `fake_ollama` that
would be tautological, and against a real model it is nondeterministic. Model resistance
belongs in P2-3's nightly judge as an added case category. The residual is recorded in
[SECURITY.md](../../SECURITY.md).

**Met 2026-10-05** by `tests/integration/test_injection_fixtures.py`: eleven adversarial
documents (plain text, Markdown, a Word paragraph and table cell, two spreadsheet cells, a
slide, white-on-white PDF text, and one per pattern kind) are each flagged with their kind,
a control is not, the instruction stays inside its fence in the assembled prompt, and an
assistant turn echoing it never reaches memory extraction. **One deviation:** the PPTX
loader does not read speaker notes, so text hidden there never reaches the model and there
is nothing to flag; the test asserts that instead, and fails the day the loader starts
reading notes. **Still open:** the P2-3 judge case category for model resistance.

### OBS-1: Token accounting per request, and cost where there is one ◐ (OBS-1a built 2026-10-09; OBS-1b optional)

> **The cost half is gone since v3.9.0 (DEL-3, 2026-11-30).** It counted only the cloud
> fallback's spend, so `llm_cost_usd_total` and its dashboard panel went with the fallback.
> The token counters stay. The text below is the ticket as built.

**The gap.** `/api/metrics` and the Grafana dashboard (`docs/grafana-dashboard.json`, 16
panels) cover traffic, retrieval latency, cache and connector sync. Nothing records how
many tokens a request consumed: no `prompt_eval_count`, `eval_count` or `usage` is read
anywhere in `src/` (checked 2026-09-26).

**Why it matters differently per backend.** Ollama on the Scaleway GPU is billed by the
hour, not per token, so there tokens are a capacity and latency signal: a prompt that
quadrupled after a `MAX_CONTEXT_LENGTH` change shows up here before it shows up anywhere
else. The LiteLLM cloud fallback is billed per token, and Scaleway has no hard spend cap
([DEPLOYMENT_SCALEWAY.md](../DEPLOYMENT_SCALEWAY.md) §8, [COST_KILL_SWITCH.md](../COST_KILL_SWITCH.md)),
so on that path cost per request is the only early signal before the invoice.

- **OBS-1a: metrics.** Read `prompt_eval_count` and `eval_count` from Ollama's final
  `done: true` chunk (`src/ollama_client.py` already parses it) and `usage` from the
  LiteLLM response. Export counters labelled by model and by path (`local` or `cloud`),
  **never** by user or workspace: label cardinality, and `/api/metrics` is readable by
  anyone holding `METRICS_TOKEN`. Cost for the cloud path from LiteLLM's cost helper;
  none for Ollama. A dashboard row, and an example alert rule on cloud spend rate.
- **OBS-1b (optional): persist per message.** Token counts on the message row (additive
  migration), so a conversation's consumption is queryable after a restart. In-process
  metrics are lost on every restart (Known Accepted Debt, first entry). Build only if
  OBS-1a's numbers are wanted historically rather than as a live signal.

**Acceptance:** `fake_ollama` emits `prompt_eval_count`/`eval_count` in its `done` chunk;
a streamed chat increments the counters by exactly those values (exact value, per
`testing.md`, not "greater than zero"); the cloud path is unit-tested against a canned
LiteLLM response; the dashboard JSON is updated and still imports.

---

## Initiative 12 — Quality plan: architecture 8 and maturity 8

> **Added 2026-10-22** from the quality plan written after that day's audit. The audit report
> is not in the repository; QP-1 records its findings register in `SECURITY.md`, as
> REMEDIATION_PLAN did for the September audit. Effort is the auditor's estimate for one
> developer with Claude Code, about 30 working days (low confidence). Dates are a proposal
> for part-time work: 2026-10-26 to 2027-01-17.

The plan closes every Medium-or-higher finding and takes architecture and maturity from
7.0 to 8. Each 8 is defined by checks a CI job or a reviewer can verify:

| Dimension | Exit criteria (all must hold) |
|---|---|
| Findings S1-S7, defects 1-3 | Each fix has a regression test that fails on the old code; `SECURITY.md` updated; shipped in a tagged release |
| Architecture | (1) zero `app.state.db` in route modules, enforced by a CI test; (2) import-linter layers contract: routes -> services -> repositories -> connection, no reverse or skip imports; (3) every workspace-scoped read and write goes through a service method taking a `Principal` and a `Scope`; (4) the `Database` mixin class replaced by per-aggregate repositories; (5) zero import cycles; (6) ADR-7 records the layering |
| Maturity | (1) unit + integration coverage sent to SonarCloud with no `src/db/` exclusions and an enforced floor; (2) e2e and `retrieval-gate` required, e2e covering 8 golden paths; (3) a written policy: patch release within 7 days of a security fix; (4) signed images with SBOM and provenance; (5) mypy `--strict` on services and repositories; (6) one external review completed and triaged |

**Out of scope:** horizontal scaling, multi-tenant SaaS, replacing ADR-1. An 8 here is a
well-built single-node appliance, not a different product. **Cannot fix:** the bus factor
stays at one human; QP-9 reduces unreviewed security changes but does not replace a second
maintainer.

**Release numbers follow semver, not the plan's draft.** The plan names v3.1.1, v3.2.0 and
v3.3.0. But the 66 commits since v3.1.0 include 11 `feat:` commits (GKB-1 and GKB-2 among
them), so the first release is a minor. QP-8's own policy requires semantic versioning.
That makes it v3.2.0 (QP-1), v3.3.0 (QP-2) and v3.4.0 (the re-audit). The re-audit has since
moved to v3.5.0: v3.4.0 became the release of QP-9's fixes (see the gate under QP-9).

### Phase 1 — close the high-impact findings (weeks 1-3)

#### QP-1 — Quick fixes and the dependency backlog -> v3.2.0 ✅ (Sprint 22; released as v3.2.0 on 2026-10-23, with QP-2's S5, S6, S7 and B608)

> **Built as written, with one deviation:** S4's `is_global` is required *in addition to*
> the category checks, not instead of them. On its own it accepts `64:ff9b::7f00:1`, the
> NAT64 form of loopback, which the old checks refused; a test pins that. Status per
> finding is in `SECURITY.md`'s October 2026 register.

- **S1 placeholder secrets.** Reject every `.env.example` placeholder for `SECRET_KEY`,
  `JWT_SECRET_KEY` and `ADMIN_PASSWORD` in every `APP_ENV`, not only production. Set a
  minimum length of 16 for `ADMIN_PASSWORD`. Set `APP_ENV=production` in `.env.example`, and
  have the nginx overlay force it. Test: a boot with each placeholder exits non-zero.
- **S3 login timing.** Verify against a precomputed dummy hash when the user is absent or
  inactive. Test: both paths call `check_password_hash` exactly once.
- **S4 SSRF range.** `safe_fetch` checks `ip.is_global` instead of address categories.
  Test: `100.64.0.1` is refused.
- **Defect 1:** an incremental UTF-8 decoder in `_validate_text`. Test: 511 ASCII bytes
  followed by a 2-, 3- or 4-byte character all pass.
- **Defect 2:** stop stripping passwords on create, change and reset; the same everywhere.
- **Defect 3:** delete the dead `require_workspace_role_dep` and `_enforce_workspace_role`.
- **Release:** tag v3.2.0, which ships everything since v3.1.0, including the aiohttp,
  Pillow, certifi and pypdf advisories (#453, #456).

#### QP-2 — Database role split and resource caps -> v3.3.0 ✅ (Sprint 23; S5, S6, S7 and B608 in v3.2.0; S2 built 2026-10-23 as option B2)

> **Built, with three deviations from the text below.**
> - **S5:** the body cap exempts the upload route. That route accepts several files,
>   each already held to `MAX_CONTENT_LENGTH` as it streams, so one total cap equal to a
>   file's limit would refuse a legitimate multi-file upload. The OOXML ratio applies only
>   to parts over 1 MB: small, repetitive XML can honestly compress past any ratio, and
>   the 200 MB total bounds those.
> - **S7:** the optional breached-password check is not built. It needs an outbound call
>   the offline appliance should not make, and nobody has asked for it.
> - **S6:** chart.js 4.5.1 and mermaid 11.17.2 are vendored under `static/vendor/`, not
>   `static/`: outside `static/js/`, so the frontend hygiene checks do not scan
>   third-party code. Each is the newest of its major at least two weeks old.
>
> B608 was as written: 42 sites annotated, the global skip removed.
>
> **S2 was built as option B2** (the maintainer's decision, recorded in ADR-5's amendment):
> - The app logs in as `localchat_app` when `PG_APP_PASSWORD` is set, which compose
>   requires. `PG_USER` owns the schema and is used at boot only.
> - The plan's separate NOLOGIN `localchat_owner` is not created: `PG_USER` keeps ownership,
>   and what S2 needs is that requests do not run as it.
> - 49 database methods reach the RLS tables without a scope. Migration `0021`'s transition
>   policy keeps them working as before. QP-4 moves each onto an explicit scope or flag,
>   and QP-5 drops the policy and adds the plan's `FORCE ROW LEVEL SECURITY`. Adding `FORCE`
>   now would bind the owner's migrations while the destination is not yet built.
> - The MCP servers still connect as `PG_USER`. (Removed 2026-12-23, see P2-8.)

- **Decide first: amend ADR-5.** The plan does not mention it, but S2 removes two things
  [ADR-5](../ADR.md) relies on.
  - **Cross-workspace reads.** The `ALL_WORKSPACES` paths (`SyncWorker`, the webhook
    receiver, an admin naming no workspace) read across workspaces by running as the owner,
    which bypasses RLS. Under `FORCE ROW LEVEL SECURITY` and a non-owner `localchat_app`
    they see nothing. ADR-5 left three ways out: give `localchat_app` `BYPASSRLS`, which
    undoes FORCE for every path; an explicit all-workspaces policy; or the second pool that
    ADR-5 rejected. This is the maintainer's call, and it is recorded in ADR-5 before code.
  - **Boot-time DDL.** `_ensure_extensions_and_tables()` and `_apply_scoped_role()` create
    tables, re-create `localchat_scoped` and grant it, at every boot. That needs
    `CREATEROLE`, which a DML-only identity lacks. Both move to the owner step in
    `docker-entrypoint.py`, next to Alembic, and `DEPLOYMENT.md` and `OPERATIONS.md` say so.
- **S2 database roles.** `localchat_owner` owns the tables and runs Alembic (NOLOGIN for the
  app); `localchat_app` is LOGIN, non-superuser, DML only; `localchat_scoped` stays as it is.
  The app connects as `localchat_app`, and migrations run as owner in the entrypoint.
  `FORCE ROW LEVEL SECURITY` goes on the workspace tables. Compose stops defaulting to
  `postgres`. Test: a CI job asserts that the runtime connection has `rolsuper = false` and
  cannot `COPY ... PROGRAM`.
- **The upgrade path is part of the ticket.** It needs a migration plus an `OPERATIONS.md`
  section for installs that run as `postgres`. `restore-proof` moves to the new roles.
- **It must work on the Scaleway managed database too.** That is not only a compose
  problem: 0018 exists because a managed identity does not get role membership by creating
  the role. Prove it on `db-dev-s` with `verify_database.py` before tagging, as P2-1b did.
- **S5 resource caps.** A request-body size middleware equal to `MAX_CONTENT_LENGTH`. Before
  an OOXML file is opened: `ZipInfo.file_size` summed against a 200 MB ceiling, plus a
  compression-ratio cap.
- **S7 password policy.** A minimum length of 12 for created users. An optional
  breached-password check behind a setting, off by default so the appliance stays offline.
  Self-service change already enforces 12 (`config.USER_PASSWORD_MIN_LENGTH`, added with
  the Account tab on 2026-10-23); S7 extends the same constant to create and reset.
- **Bandit B608.** Drop the global skip in `pyproject.toml`. Add a per-line
  `# nosec B608 — <reason>` at each of the 42 sites, so a new one fails CI.
- **S6 CSP.** Vendor chart.js and mermaid into `static/` and drop `cdn.jsdelivr.net` from
  `script-src`.

**Gate to Phase 2:** v3.3.0 tagged, and S1-S7 marked fixed in `SECURITY.md`. ✅ Met 2026-10-23.

### Phase 2 — architecture to 8 (weeks 3-10)

Boundary-first: first install the CI checks that define the target, then move one aggregate
per PR until they pass with no exceptions. `main` stays releasable every week. The layering,
recorded as **ADR-7** in QP-3, is:

1. **Routes** parse HTTP, call one service method, and map the result or a typed error to a
   response. No `db`, no SQL, no authorisation logic.
2. **Services** own authorisation and use cases. Every workspace-scoped method takes
   `principal: Principal` and `scope: Scope` and runs the access check itself, so a handler
   cannot forget it.
3. **Repositories**, one per aggregate: plain SQL with no business rules. They stay
   synchronous (ADR-2).
4. **Connection**: the pool, the scoped role switch and transactions. Unchanged.

#### QP-3 — Install the ratchets ✅ (Sprint 24; built 2026-10-23)

> **Built as written.** The allow-list is the forbidden contract's `ignore_imports` in
> `pyproject.toml` (4 lines) rather than a separate file. The cycle detection found two
> module cycles, not the dozens the 159 function-level imports suggested: most of those are
> deferred imports for start-up cost or optional dependencies, not cycles. The two are
> QP-4 tasks below. `app.state.db` was 81 on `3623840` too.

- `import-linter` with a layers contract and a forbidden contract (`src.routes_fastapi` may
  not import `src.db`). Today's violations go into an allow-list file.
- A unit test that counts `app.state.db` in `src/routes_fastapi/`, starting at today's count
  (81 on `664d19c`), and fails if the count rises. Each QP-4 PR lowers it.
- Cycle detection; the cycles behind the function-level imports become tasks.
- ADR-7 written in `docs/ADR.md`, with its row in `.claude/rules/file-map.md` updated.
- **PC-4** (the plugin-absent CI gate), pulled forward from Initiative 6.

#### QP-4 — Migrate one aggregate per PR ✅ (Sprints 25-27; finished 2026-10-24)

**Cycles to break** (found by QP-3; `KNOWN_CYCLES` in `tests/unit/test_layering_ratchets.py`):
- [x] `src.config` ↔ `src.utils.encryption`: `validate_secrets()` imported `_get_fernet`,
      and encryption reads its key from config. Config now checks the key itself
      (`_is_fernet_key`), so only encryption → config remains.
- [x] `src.utils.logging_config` ↔ `src.utils.request_id`: `request_id_var` moved into
      `logging_config`, which the middleware already imported. `KNOWN_CYCLES` is empty;
      grimp finds none (2026-10-24).

The order is by security weight, so authorisation moves first:

1. ✅ Users and auth (`auth_routes`, `users.py`, `tokens.py`), 2026-10-24: `UsersRepository`,
   `RevokedTokensRepository`, `UsersService`; `app.state.db` in routes 81 → 72, contract
   exceptions 4 → 2. The wiring it set for the rest is ADR-7's amendment.
2. ✅ Workspaces, members and API keys (`workspace_routes`), 2026-10-24: `WorkspacesRepository`,
   `WorkspaceMembersRepository`, `WorkspaceKeysRepository`, `WorkspacesService`; `app.state.db` in
   routes 72 → 58, contract exceptions 2 → 1. The access check stays in the route's `deny()`
   (ADR-7's second amendment); ontology and suggestions move with entities and documents.
   Six integration tests were edited, for the renamed methods only.
3. ✅ Documents and chunks, 2026-10-24: `DocumentsRepository`, `DocumentsService`; `app.state.db`
   in routes 58 → 51, contract exceptions 1 → 0. Upload and ingest still run through
   `DocumentProcessor`, whose split is QP-5's. The P0-1 scope guard now names repository
   methods with their attribute (`documents.retire`). Seven integration tests were edited,
   for the renamed methods only.
4. ✅ Conversations and chat, 2026-10-24: `ConversationsRepository`, `ConversationsService`;
   `app.state.db` in routes 51 → 41. Chat was already a service (`src/services/chat.py`,
   with GKB-3's `knowledge_scope`) and `api_routes` already held no `app.state.db`, so it
   changes only by writing through `db.conversations`. It is still a module of functions
   over `app.state` rather than a class; QP-5 is where `app.state` stops holding a database.
   One integration test was edited, for the renamed methods only.
5. ✅ Memories, 2026-10-24: `MemoriesRepository`, `MemoriesService`; `app.state.db` in routes
   41 → 36. `memory_routes` (the conversation endpoints) moved with aggregate 4, so this
   is `longterm_memory_routes`; the batch extraction loop moved into the service. One
   integration test was edited, for the renamed methods only.
6. ✅ Connectors and OAuth tokens, 2026-10-24, after CONN-1 was decided the same day:
   `ConnectorsRepository`, `OAuthTokensRepository`, `ConnectorsService` (which holds CONN-1's
   rules), `OAuthAccountsService`; `app.state.db` in routes 36 → 23. The admin check needs the
   request, so the route hands it to the service as a callback, called where the route used
   to call it. Found while doing it, and fixed in its own PR: a global admin who named no
   workspace created a connector with none, then got a 500 from the read-back; it is now
   a 400 before anything is written. Two integration tests were edited, for the renamed
   methods only.
7. ✅ Feedback, annotations, entities, contributions, settings, 2026-10-24: four repositories,
   `FeedbackService`, `AnnotationsService`, `ContributionsService`, and the workspace ontology
   and suggestions in `WorkspacesService`. `Database` composes no mixins any more. The ratchet
   now leaves out `_services.py`, whose job is to read the database, and counts the
   `app_state.db` spelling the first pattern missed: 4, which are `api_routes` handing the
   database to chat's functions three times (QP-5 makes chat a class) and the settings
   page's totals.
   Three integration tests were edited, for the renamed methods only.

Each PR does five things:
- adds a repository class, with the SQL moved verbatim;
- adds or extends a service, with the authorisation check;
- switches the routes over and deletes the old mixin;
- lowers the ratchet numbers;
- puts mypy `--strict` on the new modules.

Integration tests pass unchanged, and a PR that had to edit one says so.

**If only part of Phase 2 is affordable:** do QP-3 and the first two aggregates. That
captures most of the security value for about a third of the effort, and leaves
architecture near 7.5.

#### QP-5 — Finish ✅ (Sprint 28; finished 2026-10-25)

> **Correction, 2026-10-25.** ADR-5's amendment gave each QP-4 PR a second job besides the
> layering: move its methods onto a named scope or an explicit all-workspaces flag. The QP-4
> checklist above never listed it, and none of the seven PRs did it — the SQL moved verbatim.
> 47 repository methods still touch the ten RLS tables on an unscoped connection and depend
> on `0021`'s transition policy. Isolation is no weaker than before QP-4 (scoped transactions
> are unchanged), but option B is not reached. So QP-5 starts with that work:
>
> 1. ✅ The all-workspaces flag (2026-10-25, migration `0022`): `get_connection(scope=ALL_WORKSPACES)`
>    sets a transaction-local `app.all_workspaces`, which a new policy admits for any role but
>    `localchat_scoped`. Proven against Postgres with a role neither 0017 nor 0021 admits.
> 2. ✅ (2026-10-25) Each of the 47 methods opens its connection with the workspace it reads or writes, or
>    with the flag — the API-key lookup, membership checks, admin totals, purges, the global
>    tier and the connector worker are the flagged ones. A ratchet counts what is left.
>    The ratchet (`UNSCOPED_RLS_METHODS`) went 47 → 0; the ingest transaction, new
>    conversations, memories, connectors and API keys open with their workspace, and run
>    as `localchat_scoped` under the policies; the rest carry the flag.
> 3. ✅ (2026-10-25, migration `0023`) Then the migration below drops `0021` and adds `FORCE`, with an integration test that an
>    unscoped, unflagged transaction sees no rows.

- ✅ Re-scoped 2026-10-25 by the maintainer (ADR-7's amendment): `Database` stays, as the
  connection pool holding the repositories, since no route reaches it but `_services.py`.
  The last four route reads moved behind services instead: chat's three behind
  `ChatService`, the settings page's totals into `services/admin_stats.py`. (`MixinHost` went
  with the stale-code sweep on 2026-10-24.)
- ✅ Drop migration `0021`'s transition policy (by a new migration) and add `FORCE ROW LEVEL
  SECURITY` on the ten tables: every path names its scope by then (ADR-5's amendment, B).
- ✅ (2026-10-25) Split `DocumentProcessor` into `Loader`, `Chunker` and `Retriever`. That
  ends the second mixin stack. The maintainer chose composition over an `IngestPipeline`
  rename, as with `Database`: `DocumentProcessor` holds the three parts and keeps their
  public methods as one-line delegations, so its callers and most tests did not move.
- ✅ Empty the ratchet allow-lists, so the contracts become plain failures. Database access in
  route modules 0, the forbidden contract's exceptions 0, import cycles 0, unscoped RLS
  methods 0.
- ✅ radon: no function above grade C. Already true when measured (2026-10-25): 1,156
  functions in `src/`, 943 A, 185 B, 28 C, none worse.
- ✅ ADR-2's reasoning still holds, but its text says DB access "flows through `src/db/`
  mixins". It is reworded to name the repositories. An ADR whose evidence names deleted
  code reads as stale even when the decision is not.

**Gate:** all six architecture exit criteria hold on `main`. ✅ Checked on `234e5ab`
(2026-10-25): no `app.state.db` in routes and no import cycles (ratchets at 0), both
import-linter contracts kept, ADR-7 records the layering. Two hold in the form ADR-7's
amendments chose rather than the table's wording: (3) the yes-or-no check stays in the
route's `deny()` and each service method takes the `Scope` it authorised, not a
`Principal` (amended 2026-10-24; `test_object_authorization_matrix.py` holds it); (4) the
mixins are replaced by repositories, and `Database` stays as the pool holding them
(amended 2026-10-25).

### Phase 3 — maturity to 8 (weeks 3-12, alongside Phase 2)

This runs in parallel because most of it protects the refactor. Honest coverage and a
required e2e suite are what make moving 81 database calls safe, so QP-6 and QP-7's e2e work
start **before** QP-4's first PR.

#### QP-6 — Honest coverage ✅ (Sprint 24; built 2026-10-23)

> **Measured: 85.68%** of `src/`, unit and integration combined, `src/db/` included. That is
> higher than the unit-only 79.9%: the integration suite had been covering code the number
> never counted. The floor is 83.6%, in the SonarCloud workflow. Two deviations: that
> workflow is not a required check, so the floor turns a run red but cannot block a merge
> by itself, and the SonarCloud new-code condition (80%) is a setting in SonarCloud the
> maintainer applies, not something this repository can carry.

- Run unit and integration with `--cov=src`, `coverage combine`, and upload the combined XML
  to SonarCloud.
- Delete the `src/db/` entries and `app.py` from `sonar.coverage.exclusions`.
- Record the honest baseline. Set `--cov-fail-under` 2 points below it and a SonarCloud
  new-code condition of 80%. Raise the floor as QP-4 lands.

#### QP-7 — Gates ✅ (Sprints 24-26, ~4 days; e2e paths built 2026-10-24; closed 2026-11-20, the weekly answer eval moved to P2-3)

> **The eight e2e paths are built.** Paths 2 and 3 were already the golden path; the other
> six are `tests/e2e/test_access_paths.py`. Two were checked against deliberate breakage: a
> logout that skips `revoke_token`, and an upload guard lowered to viewer. Both turned the
> suite red. Writing them found that `GET /api/users/me` answered a revoked token with its
> user id and roles; fixed the same day, and the replay test probes `/api/workspaces`, which
> refuses with 401 where `/users/me` answers anyone with 200. The 20-green-runs count for
> making `e2e` required starts with this suite, not the old two tests.

- e2e grows from 2 golden paths to 8:
    1. login and logout
    2. upload with progress
    3. chat with cited sources
    4. workspace switch
    5. a viewer cannot upload
    6. an admin creates a user with membership
    7. an API key reaches only its workspace
    8. a revoked session is refused
- ✅ (2026-10-30) **e2e and `retrieval-gate` are required**, after more than 20 consecutive
  green runs each on `main`; `core-without-plugins` joined with them.
- ✅ (2026-10-25) Mutation testing (TQ-3) extends from 2 modules to the new services layer, with an 80% kill
  floor, nightly. Eleven services joined; five started under the floor (passwords 57%,
  users 74%, connectors 68%, memories 67%, feedback 44%) and all are above it now, the
  lowest at 85.7%. Two survivors were real gaps: an inactive user with the right password
  was not proven refused, and nothing proved the users service never returns a hash. The
  work also found the gate filing a mutant that breaks test collection as a survivor;
  fixed. A full run is about 80 minutes, so the job's limit went from 90 to 180.
- ➡️ (2026-11-20) The weekly answer-level eval moved to P2-3,
  whose judge calibration it waits on. Held here, it kept a ticket whose gates were all built
  marked open for a decision that is not about gates.

#### QP-8 — Release engineering ✅ (Sprint 25-26 and 29; policy and security.txt 2026-10-29, signed images 2026-10-30)

- ✅ (2026-10-29) `CONTRIBUTING.md` holds the release policy: semver, and a patch release within 7 days of
  any fix for a security advisory or a dependency CVE. Dependabot security PRs trigger it.
- ⏭️ (2026-10-30) Tagging stays manual, by the maintainer's decision: release-please is
  dropped. It needed a PAT or App token, because a PR or tag made with `GITHUB_TOKEN`
  triggers no workflow, and it force-pushes its branch over a hand-edited changelog.
  Instead, the publish workflow refuses a `v*` tag that does not match `APP_VERSION`.
- ✅ (2026-10-30) Images are signed with cosign keyless, with an SBOM (syft) and SLSA
  provenance attested to the registry. Verification is documented in `DEPLOYMENT.md`.
- ✅ (2026-10-29) GitHub private vulnerability reporting is on, and a `security.txt` points at it.

#### QP-9 — Independent review ✅ (Sprint 28; review 2026-10-30, fixes in v3.4.0)

> **Re-scoped 2026-10-25 by the maintainer: no human reviewer.** The reviewer is a separate
> agent session, given the diff and a fixed checklist and not the author's conversation.
> There is no `CODEOWNERS` and no required review: the review is posted under the
> maintainer's account, and GitHub never counts an author's approval, so a required review
> would block every PR to these paths and nothing could satisfy it. The maintainer reads the
> review before merging. Maturity criterion (6) is met by such a review, not an external one.

- ✅ (2026-10-25) `CONTRIBUTING.md` names the security-critical paths (`security_fastapi.py`,
  `services/`, `db/connection.py`, migrations, the `Dockerfile`), the checklist, and what
  the review is not: an approval, or a second maintainer.
- ✅ (2026-10-30) One full review of the security core and the service layer by a separate
  agent session. Twelve findings, R-1 to R-12, are triaged in `SECURITY.md`. R-1 to R-7 are
  fixed; R-5's ratchet and R-8 to R-12 are QP-10.

**Gate:** all six maturity exit criteria hold. Tag v3.5.0 and re-run the audit. ✅ Met
2026-10-31: v3.5.0 is the release; the re-audit runs against its tag.

> **Moved from v3.4.0 to v3.5.0 on 2026-10-30, by the maintainer's decision.** The review's
> fixes (R-1 to R-7) merged on 2026-10-30, so the 7-day security release falls due on
> 2026-11-06, while criteria (2) and (4) do not hold yet. v3.4.0 ships the fixes on time and
> makes no claim about the maturity 8; v3.5.0 does, once both criteria hold. Holding the
> fixes until the gate is met was rejected, and so was backporting them to v3.3.1: they stand
> on QP-4's services and QP-5's scoped connections, which 3.3.0 does not have. Criterion (2)
> held later the same day, when the three checks became required. (4) held once #514 merged
> and its first signed image verified with `cosign verify` and `gh attestation verify`.
> Checking the gate before tagging found (5) short: `chat`, `admin_stats` and `logs` were
> not on the strict mypy list. They were typed and added on 2026-10-31, with a test that
> keeps every service and repository on it.

#### QP-10 — The review's open findings ✅ (done 2026-11-11, released as v3.6.0)

From `SECURITY.md`'s QP-9 register, in this order:

1. ✅ R-8: feedback and annotations accept a conversation or chunk id from another workspace.
   Each id is now looked up in the caller's scope first.
2. ✅ Item 13: a password change ends the account's other sessions (`tokens_valid_after`,
   migration 0024).
3. ✅ R-10: admin user routes take raw dicts; the last-admin count ignores `is_active`.
4. ✅ R-5b: a ratchet over the `ALL_WORKSPACES` call sites, each with a recorded reason.
5. ✅ R-9, R-11, R-12: purge preconditions, the image's file ownership, GraphRAG's scope.

#### QP-11 — Replace `litellm` (ADR-4) ✅ (built 2026-11-07, taken ahead of the rest of QP-10)

A direct OpenAI-compatible client replaces `LiteLLMClient`, and `litellm` leaves
`requirements.in`. That ends `SECURITY.md` item 12, the suppressed CVE-2026-114612.

Done: `OpenAICompatibleClient` over `httpx`. `CLOUD_BASE_URL` replaces `CLOUD_PROVIDER`, and
the cost of a cloud call comes from two price settings now that litellm's price table is
gone. Moved ahead of QP-10 on 2026-11-07, when a Dependabot alert for the suppressed CVE
led to a bump (#522) that would have reversed ADR-4.

| Risk | Likelihood | Effect | Mitigation |
|---|---|---|---|
| Refactor regressions in authorisation | Medium | High | SQL moved verbatim; integration tests pass unchanged; mutation gate on services before routes switch |
| Role split breaks existing installs | Medium | High | Upgrade migration, documented manual path, `restore-proof` on the new roles, called out in the v3.3.0 notes |
| Role split works in compose but not on Scaleway | Medium | High | Proved on `db-dev-s` before v3.3.0 is tagged (QP-2) |
| Feature work collides with the refactor | High | Medium | GKB-3 lands before QP-4 reaches chat, and PC-1..3 wait for QP-5; once an aggregate has moved, feature PRs use the new layering and the ratchet enforces it |
| The honest coverage baseline is low | Medium | Medium | The floor is set from the measured value, not a target |
| Effort overrun | Medium | Medium | Phases are independently releasable, so stopping early still leaves `main` better |

---

## Initiative 13 — Retrieval flexibility: fit retrieval to the corpus and the question ⬜ (future work, unscheduled)

> **Added 2026-10-23, deliberately unscheduled.** The maintainer's call: the root cause is in
> the *use*, not the application. It does what it was built for, and the corpus and the
> questions asked of it do not fit that. What the application can offer is flexibility to
> cope with the use. This sits behind Initiative 12 and is picked up when it is wanted.

**What was observed.** A Dutch service catalogue (977 chunks) was asked to "describe the
optional services", meaning one chapter of it. A read-only run against the live stack showed:

- Of 144 candidate chunks, the semantic scores all fell between 0.698 and 0.740. In a band
  that narrow, which nine reach the prompt is close to chance. `nomic-embed-text` is trained
  mostly on English and barely separates Dutch passages.
- Two of the nine chunks returned were about optional services; 66 in the document mention
  them. The chapter heading (chunk 413) was not returned; the table of contents was.
- The question asks for a summary of a whole chapter, dozens of chunks long. Top-k retrieval
  returns about ten snippets that resemble the question, so it cannot answer it even with a
  perfect embedding model.
- The cross-encoder was not the cause: with it on or off, the same nine chunks came back,
  and with it on, the two relevant ones moved to the top. It is still English-only.

**What flexibility would cover it.** Each item is a capability with a setting, not a
change of default behaviour. Each is measured with `scripts/eval_answers.py` against the
2026-10-05 baseline (recall@1 0.41) before it is offered.

- **RF-1: the embedding model is a real choice.** `OLLAMA_EMBEDDING_MODEL` is configurable,
  but `document_chunks.embedding` and `memories.embedding` are fixed at `vector(768)`, so
  only 768-dimension models fit. The task: the dimension follows the model (an additive
  migration), re-embedding is an explicit admin action with progress, and the eval picks the
  default for a non-English corpus.
- **RF-2: section-aware retrieval.** Store the heading path of each chunk at ingest
  (the chunker already sees the `#` headings). A question about a chapter can then be
  answered from the chapter, either in full or through a summary, instead of from ten
  similar snippets. Offered as a retrieval mode, not a replacement.
- **RF-3: a configurable reranker.** The base cross-encoder is fixed to
  `cross-encoder/ms-marco-MiniLM-L-6-v2`. A setting for the base model would allow a
  multilingual one. Small, and worth measuring only after RF-1.
- **RF-4: the lexical arm's language.** `chunk_tsv` uses the `simple` text-search
  configuration (no stemming), so `dienst` and `diensten` do not match. A per-installation
  language would let the lexical arm carry more weight where the embedding model is weak.
- **RF-5: overview questions.** *Added 2026-10-30. A direction, not a decision.* Top-k
  retrieval returns a handful of fragments that resemble the question, so it cannot answer
  questions about the whole: "how many contracts end in 2027", "what are the recurring
  themes", "summarise everything on X". RF-2 covers one chapter; RF-5 covers the corpus.
  Overview is computed ahead of the question and made retrievable, or computed over
  everything on explicit request. Candidates, in the order recommended:
  1. **The user chooses the mode.** A selector beside the GKB-3 tier selector: *Find* (today's
     path) or *Overview*. Not a classifier deciding per question: that is the second model
     in the request path ADR-6 rules out.
  2. **Structured extraction at ingest.** Fixed fields per document (party, date, value,
     type) in a table, so counting and filtering become queries rather than searches. The
     only candidate besides 4 that is *complete*; the price is knowing the fields in advance.
     Letting the model write SQL from the question would also need ADR-6 reopened and RLS
     proven to hold for generated queries; fixed, parameterised queries would not.
  3. **Document- and section-level summaries,** indexed beside the chunks, so a broad
     question matches a summary and a narrow one a chunk. Builds on RF-2's heading path.
  4. **Map-reduce over a selection,** for the *Overview* mode: a partial answer per document,
     then one combined. Complete and checkable, slow and costly; a report, not a chat turn.
  5. **GraphRAG community summaries** (global search). The spaCy-entity GraphRAG with 1-hop
     query expansion was removed on 2026-11-27 (DEL-2), so this starts from nothing. Only worth it when the
     questions are about connections across many documents: indexing cost and keeping the
     summaries current on every change are the main objections.
  Open before anything is built: whether overview questions are frequent enough to earn
  this, which fields 2 would extract, and how to measure it. recall@k does not measure
  completeness, so `scripts/eval_answers.py` needs overview cases with a known complete
  answer first. Only 2 and 4 guarantee completeness; 3 and 5 make it likelier.

**Not in scope:** a second model in the request path to rewrite or route questions (ADR-6:
the generation path is a deterministic pipeline unless an answer-level eval says otherwise).

---

## Initiative 14 — Deployment patterns: proven recipes, not hours of debugging ⬜ (unscheduled)

> **Added 2026-11-14, from #536.** Someone who wants to run LocalChat should be able to pick
> the pattern that matches their environment and get a working stack without hours of
> debugging. Two deployments already work and are documented, but each in its own shape:
> your own PC in [DEPLOYMENT.md](../DEPLOYMENT.md), and Scaleway in
> [DEPLOYMENT_SCALEWAY.md](../DEPLOYMENT_SCALEWAY.md) with its scripts in `scripts/scaleway/`.
> A third, a managed workstation, was reported in #536 and is not reproduced yet.

**What a pattern is.** One file per pattern under `docs/deployment/`, in one format:

- the environment it is for, and its prerequisites;
- the topology and configuration;
- persistent state: data, uploads, models;
- how models and images arrive, and what network access that needs;
- the security boundaries: proxy, certificates, open ports;
- deploy, verify, upgrade and tear down;
- known pitfalls as symptom, cause and fix: the hours someone else already spent.

A pattern may have its own scripts, under `scripts/deploy/<pattern>/`: deploy, verify,
tear down. Existing guides stay as reference, and a pattern links to them rather than
copying them.

**When a pattern is proven.** A pattern is developed by deploying and tearing down, again
and again. It is **proven** when its own scripts run deploy, verify and tear down end to end
**twice in a row without an error or a manual step**, from a clean start. Every cycle is
recorded in the pattern's file: the date, the commit, the duration and the result. A failed
cycle resets the count to zero. A pattern that is not proven says so at its top. A changed
script needs two clean cycles again before the pattern counts as proven.

### DP-0 — The format and its index

`docs/deployment/README.md`: which pattern fits which situation, each pattern's status, and
its last two cycles. The test that checks repository paths in the docs covers the new files.

### DP-1 — Your own PC (Docker Compose, unrestricted network)

The default deployment: `docker compose up -d` on a machine you control, models pulled
from the internet. It is in DEPLOYMENT.md and works, but has no deploy or tear-down script.
The cycle runs as its own Compose project on its own ports and volumes, so it never touches a
stack already running on the same machine.

### DP-2 — Scaleway

The scripts exist: `provision.sh`, `deploy_container.sh`, `deploy_embeddings.sh`,
`verify_deployment.py` and `panic_teardown.sh`. They are joined into one cycle and proven
twice. Every cycle bills, so the pattern records what one cycle costs. The billing
alert stays in place throughout.

### DP-3 — A managed workstation (candidate)

Windows with WSL2, Docker Desktop and a GPU, behind a managed network. Reported in #536:
pulling models from inside the runtime fails, probably on a proxy, certificates or network
policy, not on the hardware. It stays a candidate until it has been reproduced.

1. Find the layer that fails: the host, WSL2, the container, the proxy, or Ollama.
2. Bring one known-good model in through a route the environment allows: a pull on the
   host, pre-filled model storage, an offline import, an internal mirror, or a configured
   proxy and trusted certificate. Never bypass TLS or the network controls.
3. Recreate the containers; the model is still there and loads through LocalChat
   without a download at startup.
4. Only then test inference on the GPU, and record that separately.

**Order:** DP-0, then DP-1 and DP-2, which exist already and only need to be proven, then
DP-3.

---

## Sprint Plan

| Sprint | Tickets | Est. duration |
|---|---|---|
| 1 | HK-1..HK-6 ✅ done & merged (#105): hygiene, config consolidation, Flask eliminated, docs synced, CI gate | — |
| 1b | HK-7 ✅ (data-access boundary sealed, #116) + HK-8 ✅ (Ollama async/httpx) + HK-9 ✅ (handler boundary) — all done & merged | — |
| 2 | CW-1 (document soft-delete pilot) ✅ done & merged (#119) | — |
| 3 | CW-2a + CW-2b (conversations, users) ✅ done & merged (#124) | — |
| 4 | CW-2c + CW-2d + CW-2e + CW-2f (workspaces, memories, annotations, connectors) ✅ done & merged (#126) | — |
| 5 | BUG-1 + BUG-2 (memory workspace scoping, web citation loss) ✅ done & merged (#208, #209) | — |
| 5b | BUG-3 (workspace member routes had no authorisation) ✅ done & merged (#217) | — |
| 6 | RBAC-1 (enforce the workspace role tier) ✅ done & merged (#221, #219, #220, UI half; fixes #222, #223, #225) | — |
| 6b | RBAC-2 (route permission audit) ✅ done — see [PERMISSIONS.md](../PERMISSIONS.md); CW-3 (audit log) ⏭️ deferred to v4.0 | — |
| 7 | MM-1 (environment-aware model availability) ✅ done & merged (#120) + MM-2 (runtime resource isolation) ✅ done & merged (#210) | — |
| 7b | BUG-4 (bind a connector to its creator; six `or "admin"` fallbacks in the OAuth routes) ✅ done & merged (#308) | — |
| PG-0..PG-8 | **Production-grade hardening** ✅ — see [PRODUCTION_PLAN.md](PRODUCTION_PLAN.md). Gated everything below; **gate lifted 2026-08-31**. | done |
| 8 | GKB-1 (schema + two-tier retrieval) ✅ 2026-10-09 — read-only global tier under RLS (0019) | 1 week |
| 9 | GKB-2 (contribution workflow) ✅ backend 2026-10-19 (admin-only contribute, migration 0020), UI 2026-10-20 | 1 week |
| 10 | PC-1 ✅ 2026-11-11 (manifest, services, the core's role gate) + PC-2 ✅ 2026-11-13 (hooks, scheduler) | 1 week |
| 11 | PC-3 ✅ 2026-11-15 (#548) + PC-4 ✅ 2026-10-23 (built in Sprint 24) -> **v3.7.0**, with PC-1, PC-2 and the malformed-id fixes (#546, #551) | 1 week |
| 12 | PR-1 (pricing plugin — private repo) ⏸️ **parked 2026-11-22** — see Initiative 7 for what reopens it | — |
| 13 | CONN-1 (connector authorisation model — decision, no code) ✅ decided 2026-10-24, as proposed; creation stays `ws:owner` | — |
| 14 | CONN-2 (connector UI in the document section) ⏸️ **parked 2026-08-26** — see the ticket for what stays true while it is | — |
| 15 | P2-6 (PyJWT) ✅ 2026-09-20 + P2-4a (asserts) ✅ + P2-4b (`BLE001`) ✅ 2026-09-21 — **sprint complete**. P2-6 retired two open Dependabot alerts. P2-4b was the one item that was not mechanical: 120 handlers read individually, 4 narrowed, 11 that were failing silently given a log | 3–4 days |
| 16 | P2-2a (security smoke against the shipped compose) ✅ 2026-09-25 + P2-2b (object-authorization matrix over the wire) ✅ (#399) + P2-1b (row-level security) ✅ 2026-10-02 (#400, #404, #406, #407) — **sprint complete** | 1 week |
| 17 | P2-7 (docs split + path/endpoint tests) ✅ 2026-10-04 (#416, #417, #420, #421) + P2-5 (CPU-only torch) ✅ 2026-10-02 (#408) — **sprint complete** | 1 week |
| 18 | P2-3 (answer-level retrieval evaluation) ◐ baseline merged 2026-10-02 (#410); judge `v3` 2026-11-21 (#559); what is open is listed under Sprint 30 — decides DEL-2 | 1–2 weeks |
| 19 | EV-1 (retrieval regression gate on every PR) ✅ 2026-10-04 — required since 2026-10-30; found and fixed the lexical arm (#422) | 2–3 days |
| 20 | GR-1a + GR-1b + GR-1c (retrieved content as untrusted input) ✅ 2026-10-05 | 1 week |
| 21 | OBS-1a (token accounting, cloud cost) ✅ 2026-10-09 + OBS-1b if wanted | 3–4 days |
| 22 | QP-1 (S1, S3, S4, defects 1-3) -> **v3.2.0** ✅ | ~2 days (week 1) |
| 23 | QP-2 (S2 role split incl. Scaleway, S5, S7, B608, S6) -> **v3.3.0** ✅ | ~3 days (weeks 2-3) |
| 24 | GKB-3 (chat reads the global tier) ✅ #467 + QP-3 (ratchets, ADR-7, PC-4) ✅ #468 + QP-6 (honest coverage, 85.68%) ✅ #469 + QP-7 e2e, 8 paths ✅ | ~1 week (weeks 3-4) |
| 25-27 | QP-4 (one aggregate per PR; CONN-1 decided before connectors) ✅ alongside QP-7 + QP-8 | ~12 days (weeks 4-9) |
| 28 | QP-5 (scope every path, compose `DocumentProcessor`; `Database` stays) ✅ + QP-9 (agent review) ✅ -> **v3.4.0** (the review's fixes); the re-audit moves to **v3.5.0**, once QP-7's required checks and QP-8's signed images hold | ~1 week (weeks 10-12) |
| 29 | QP-8's signed images ✅ + strict typing on every service ✅ -> **v3.5.0** ✅ 2026-10-31, re-audit; then QP-10 ✅ (#521, #524-#529) and QP-11 ✅ #523 -> **v3.6.0** | ~1 week |
| 30 | Answer quality from P2-3's findings: #556 (complete answers, not concise) ✅ + #558 (office formats: rank lexical-only hits, rerank a wider pool) ✅ + #559 (judge prompt `v3`) ✅ + #561 (SonarCloud backlog, 214 issues) ✅ + re-baseline ✅ 2026-11-23 (#564; the judge now sees the whole context) + held-out judge check ✅ 2026-11-25, AI-graded (#569: `answer_correct` reads about 0.15 high) + human calibration replaced by a strong model's blind grades (decided 2026-11-27) + faithfulness calibrated ✅ 2026-11-27 (-0.08 bias, errors both ways) + answers flag missing evidence ✅ 2026-11-27 (prompt rule 2; 3 confidently wrong answers became honest, 1 correct one gained a needless refusal) — **sprint complete** -> **v3.8.0**, with DEL-2's removal of GraphRAG | 1 day |
| 31 | DEL-3 (subsystems removed on usage grounds, decided 2026-11-30): (a) three settings nothing read #579 ✅ + (b) the agent layer and the planner's `tools` field #580 ✅ + (c) the cloud fallback #581 ✅ — **sprint complete** -> **v3.9.0** | 1 day |
| — | Initiative 13 (RF-1..RF-5, retrieval flexibility) — future work, unscheduled by decision (2026-10-23; RF-5 added 2026-10-30) | — |
| — | Initiative 14 (DP-0..DP-3, deployment patterns) — unscheduled (2026-11-14) | — |
| **Status** | Sprints 1–11, 13 and 15–31 done; 12 and 14 parked. The August estimate this row carried (~22 weeks) described a plan re-ordered twice since | — |

**Execution order from 2026-10-22** (followed through Sprint 11, finished 2026-11-15; kept as the record of why). Finish Sprint 9 (#452). Then Sprints 22 to 28, in
order; inside them, Phase 3 runs alongside Phase 2. Then Sprint 29, then Sprints 10 and 11 on top of the new
service layer (PC-4 has already shipped in Sprint 24), then 12 to 14. Three reasons fix this order:
1. Security fixes ship before any refactor: Phase 1 is alone for its first two weeks.
2. Anything a refactor would otherwise move twice goes either before the refactor (GKB-3) or
   after it (PC-1..PC-3).
3. Anything that makes the refactor safe goes in before its first PR (ratchets, coverage,
   e2e).

Three open items are absorbed rather than scheduled separately:
- EV-1's "not yet required" closes in QP-7.
- P2-3's calibration becomes QP-7's prerequisite. (Undone 2026-11-20: the weekly eval that
  needed it moved to P2-3, and QP-7 closed.)
- CONN-1 becomes QP-4's prerequisite for the connectors aggregate.

> **Dated notes on how this plan changed** — sprint completions, re-orderings, tickets added or re-scoped — are in [history/ROADMAP_LOG.md](ROADMAP_LOG.md).
> The core is fully shippable at the end of Sprint 11, which now runs after Sprint 28. PR-1 lives in the private repo and cannot affect core stability — the worst case for a pricing failure is that one private directory does not ship.

---

## Known Accepted Debt

Findings from the 2026-07 external code-quality audit that are real but deliberately not fixed this round. Recorded here, in the style of SECURITY.md's ECDSA-CVE entry, so they're a documented decision rather than a rediscovered surprise.

- **Multi-instance concurrency** (`AppState`/`MetricsCollector` in-process state, the Alembic migration race, `SyncWorker`'s duplicate connector polling, and the core scheduler's tick, one daemon thread per process since PC-2 replaced the reranker's `threading.Timer`) — all are per-process state with no cross-process coordination; each races or silently diverges at >1 worker or >1 replica. **Why parked**: `UVICORN_WORKERS` now defaults to `1` (Dockerfile/docker-compose) — this app is single-instance by design today, so the defect class is unreachable, not fixed. (This entry used to rest its case partly on the Helm chart's `replicaCount: 1`. PG-0 **deleted the chart** on 2026-08-05, which removes the second replica source entirely rather than pinning it — a stronger reason to park, resting on one setting instead of two.) **Re-review trigger**: before ever running >1 worker or >1 replica, this whole class needs a coordination layer (shared cache backend, a distributed lock for migrations/sync/scheduler, or a real metrics aggregator).

- ~~**`Database` god object**~~ — **resolved 2026-10-24 (QP-4).** It composes no mixins: it is the pool holding one repository per aggregate, and only the service providers reach it (ADR-7).

- **`OllamaClient` split** (chat, embedding, model CRUD, vision, GPU info all on one class) — the shape the `Database` god object had before QP-4. **Why parked**: works, tested, no functional gap; splitting is cosmetic. **Re-review trigger**: this pointed at the `Database` entry above, resolved by QP-4 on 2026-10-24. Its own: when a change first has to edit two of these concerns at once, split it the way `Database` was, one client per concern.

- **No FastAPI `lifespan` protocol — shutdown is `atexit` + `signal.signal(SIGINT/SIGTERM)` instead** (`src/app_bootstrap.py`). **Why parked**: correctly closes DB pools and stops background threads today, in the single-worker process this app actually runs as; migrating to `lifespan` is a framework-idiom cleanup, not a fix for an observed failure. **Re-review trigger**: an observed shutdown-ordering bug (a resource freed twice, or not at all), or a move to a process manager that doesn't deliver `SIGTERM` the way `atexit` expects.

- **`STATE_FILE` (`app_state.json`, `src/config.py`) resolves relative to the working directory, not to a guaranteed-writable path.** `AppState.set_active_model()` / `set_rag_param()` write it; `_save_state()` catches and logs any failure rather than crashing, so every failure mode here is silent-degrade.
  **Rewritten 2026-08-27 — the evidence this entry was built on no longer exists.** It argued from the Helm chart's `readOnlyRootFilesystem: true`, concluded that "on a real Helm deployment today, every write fails", and set its re-review trigger as "before the Helm chart is used for a real deployment". **PG-0 deleted the Helm chart on 2026-08-05** (`8294604`), three weeks before this was last edited. The failure it described is now unreachable and the trigger it named can never fire — an entry that had quietly become undismissable rather than parked.
  **What is actually true under the two supported topologies**, re-derived from the code:
  - **Docker.** *Since R-11 (2026-11-08) `/app` belongs to root and the image sets `STATE_FILE=/app/data/app_state.json` on the `app_data` volume, so the state now survives recreation; the coherence argument below still stands.* Before that: `WORKDIR /app`, `/app` is `chown`ed to uid 65532, and nothing sets `read_only`. The write **succeeds**. But the `app` service mounts only `app_uploads:/app/uploads` and `app_logs:/app/logs`, so `/app/app_state.json` sits in the container's writable layer and is **lost on every container recreation** — `docker compose up -d --build`, an image bump, any `docker compose down`. The active model and RAG parameters silently revert to their config defaults.
  - **Host run.** Writes land in the working directory and persist. No failure.
  So the defect survived the chart's deletion, but it is *lost on redeploy*, not *fails on write* — a different symptom, a different trigger, and one that fires on the topology the project actually ships.
  **The fix is unchanged, and the reasoning for it is stronger.** `AppState` is shared mutable config; a writable path or a volume mount gives persistence without coherence. The destination is a small `app_settings` table in the Postgres this app already requires, read and written through `src/db/` like every other piece of durable state. That closes the redeploy loss, the multi-instance divergence in the first bullet of this section, and any future read-only-filesystem constraint, instead of patching each symptom separately. **Re-review trigger**: the first time a support question is "why did my active model reset?", or before any deployment where redeploys are routine — which is every containerised one, so this is closer to scheduled than parked.
  **The generalisable point**, and why the correction is recorded rather than quietly applied: this entry was *verified when written* — it says so, "verified while writing this entry" — against a file that was deleted three weeks later. Accepted-debt entries are the documents least likely to be re-read, and the most likely to outlive their evidence. Ch. 18's rule applies to a debt register as much as to a ticket.

- ~~**`gunicorn==26.1.0` is a runtime dependency nothing invokes**~~ — **resolved 2026-09-03.** Found by the 2026-08-27 documentation audit: declared in `requirements.in`, compiled into `requirements.txt`, installed into the production image, and invoked by no `Dockerfile`, compose service, workflow or module. Everything is uvicorn. The leftover was from HK-4, which ported the MCP servers off gunicorn and left the dependency behind. The trigger this entry named — "the next `pip-compile` run for any reason" — fired when Dependabot #347 forced a recompile, and gunicorn went with it, along with the `GUNICORN_TIMEOUT` constant, its `.env.example` line and its `CONFIGURATION.md` row. Those three had drifted apart anyway (300 against 600 against 600), which is what an unused setting does. See [ADR-4](../ADR.md).

- **Two PBKDF2 implementations** (`Werkzeug==3.1.8` is a direct dependency existing solely for `generate_password_hash`/`check_password_hash` in `src/services/passwords.py` (in `src/db/users.py` until QP-4), while `src/security_fastapi.py` hand-rolls the same PBKDF2-SHA256 construction via `hashlib` for the admin fallback account) — one primitive, two implementations, one of them justifying a whole dependency. Found by the 2026-08-19 external audit. Both are sound: random salt, `hmac.compare_digest` on the hand-rolled side. **Why parked**: consolidating means touching password hashing to remove a dependency, and getting it wrong locks every user out for no security gain. Worth noting HK-4 ("eliminate Flask") named Flask, Flask-JWT-Extended, Flask-Limiter and Flask-CORS but not Werkzeug, and HK-6's regression gate greps only for `flask` — so a `werkzeug` import passes it. **Re-review trigger**: the next time either hashing path changes for another reason, or the dev/prod dependency split above is done and the runtime dependency list gets a proper audit.

- ~~**Dual schema ownership**~~, **resolved 2026-12-22.** `_ensure_extensions_and_tables()` is gone; its tables are migration `0001`, and Alembic owns the whole schema. Verified by comparing `pg_dump -s` output: databases upgraded from v3.0.0-beta.1, v3.1.0 and v3.9.0 are identical to what the old code produced, and a new one differs only in the order of two columns.

- **Coverage exclusions, pytest side** (`pyproject.toml`'s `[tool.coverage.report] exclude_lines`) — reviewed line by line: `pragma: no cover`, `def __repr__`, `raise NotImplementedError`, `if TYPE_CHECKING:`, `@abstractmethod`, `if __name__ == "__main__":`. **Why parked**: every entry is standard defensive/boilerplate exclusion; none hides untested business logic. **Re-review trigger**: any new addition to this list without the same standard-boilerplate justification should be rejected in review.
- **Coverage exclusions, SonarCloud side** (`sonar-project.properties`' `sonar.coverage.exclusions`) — a distinct mechanism from the entry above; excludes whole files from SonarCloud's reported metric rather than specific lines from pytest's. Originally `src/db/**` wholesale, justified as "requires a live PostgreSQL instance." Checked against actual fast-suite coverage and found the justification stale for `documents.py` specifically — `tests/unit/test_db_operations.py`/`test_db.py` exercise it extensively via mocked connections, no live DB needed, right as it gained the new atomic-replace path. **Action taken**: narrowed the exclusion to name the other 12 files explicitly instead of the whole directory, so `documents.py` is now measured like any other unit-tested module. **Re-review trigger**: if another `src/db/*.py` file gains equivalent mock-based fast-suite coverage, narrow the list further rather than leaving it excluded by directory-membership alone.

---

## What This Does Not Cover

| Item | Decision |
|---|---|
| Multi-tenancy / SaaS isolation | Out of scope — LocalChat is self-hosted |
| OAuth / SSO for viewer-only access | Defer to v4.0 |
| Row-level security in PostgreSQL | ~~Defer~~ — **reversed**: built as defence in depth under P2-1b (enforced 2026-09-29); see [ADR-5](../ADR.md) |
| Purge scheduler (auto-purge after N days) | Defer — manual purge is sufficient; scheduled purge is a separate feature |
| Automatic signal extraction pipeline | Defer — human-curated retrospectives are the contribution model; ML extraction is v4.0 |
| GKB staleness / decay scoring | Defer — `archived_at` column reserved; active staleness weighting is a future retrieval improvement |
| Speculative plugin services/hooks | Not built ahead of need — catalogue grows on demand per `.claude/rules/plugins.md` |
| AMD GPU backend (MM-1) | Interface defined; implementation left as a community contribution — cannot be tested without ROCm hardware |
| Pricing plugin in core repo or core tests | Never — pricing is private and the `core-without-plugins` gate forbids the dependency |
| Pricing plugin implementation (Initiative 7) | Parked 2026-11-22 — not in scope for self-hosted single-GPU deployment; design artefacts in private repo; reopens on a named need, after P2-3's answer-quality items (see Initiative 7) |
