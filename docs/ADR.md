# Architecture Decision Records

The decisions that shape LocalChat, so that nobody has to argue them twice. A decision belongs
here when reversing it would change the structure of the codebase rather than one module.

Each record says what holds today, why, what it rules out, and what would reopen it. When a
decision changes, its record is rewritten. The full text of ADR-1 to ADR-7 as they were argued,
with every amendment, measurement and rejected option, is in
[the version of 23 December 2026](https://github.com/jwvanderstam/LocalChat/blob/ec1c1389384f5e9544ebc6a1a340a40671f37004/docs/ADR.md).

| Record | Decision |
|---|---|
| [ADR-1](#adr-1-localchat-is-a-single-node-appliance) | One node, one process, up to 25 users |
| [ADR-2](#adr-2-the-database-layer-is-synchronous) | The database layer is synchronous |
| [ADR-3](#adr-3-the-image-has-no-shell-and-no-package-manager) | The image has no shell and no package manager |
| [ADR-4](#adr-4-withdrawn-how-a-cloud-model-is-reached) | Withdrawn: there is no cloud model |
| [ADR-5](#adr-5-the-database-enforces-workspace-isolation) | The database enforces workspace isolation |
| [ADR-6](#adr-6-answers-come-from-a-fixed-pipeline) | Answers come from a fixed pipeline, not an agent |
| [ADR-7](#adr-7-four-layers-held-by-contract) | Routes, services, repositories, connection |
| [ADR-8](#adr-8-localchat-is-an-mcp-server-with-one-read-only-tool) | One read-only MCP tool, inside the application |

---

## ADR-1: LocalChat is a single-node appliance

**Accepted 2026-08-05.**

**Decision.** LocalChat is a self-hosted appliance for a small team, up to 25 users, on one
node and in one process.

**Why.** The active model, the rate limits, the caches, the pending OAuth logins and the
scheduler live in the process. With one process that is simple and correct. With two they
disagree, and nothing reports an error.

**What this rules out:** multi-tenant hosting, horizontal scaling, and the shared state both
would need. More than one uvicorn worker stops the boot.

**Revisit when** a concrete deployment needs a second replica. That it might need one, or that
the architecture would be more interesting, is not a reason.

---

## ADR-2: The database layer is synchronous

**Accepted 2026-08-05.**

**Decision.** The `psycopg` pool is synchronous, and blocking work runs in the threadpool.
Rewriting the layer to async `psycopg` or `asyncpg` is rejected, not deferred.

**Why.** For 25 users on one node the event loop is not the bottleneck; the model is. An async
driver would force every caller of `src/db/` to become async and make nothing faster.

**The cost of being wrong is one layer.** All SQL is in the repositories, reached only through
the services (ADR-7).

**Revisit when** ADR-1 is superseded, and not before.

---

## ADR-3: The image has no shell and no package manager

**Accepted 2026-08-19.**

**Decision.** Both build stages use Docker Hardened Images, pinned by digest:
`dhi.io/python:3.12-dev` builds the virtual environment and `dhi.io/python:3.12` runs it, as uid
65532.

**Why.** An attacker who gets into the container finds no shell to use and no package manager
to install with, and the process never holds root. At adoption the same application scanned at
121 known vulnerabilities on `python:3.12-slim` and 20 on this base, with the critical ones
going from 2 to 0. Those counts change every week; the missing shell does not.

**What this rules out:**

- Installing anything at runtime. A system library that the wheels do not bring along is copied
  from the build stage.
- Shell-form `CMD`, `HEALTHCHECK` or `RUN` in the runtime stage. `docker-entrypoint.py` expands
  the variables instead.
- `docker exec <container> sh`. Use `--entrypoint python`.
- Trusting a green build. A missing library is a SIGSEGV on import, not a build error, so
  `docker-smoke` boots the image.

**Revisit when** a scan of both bases on the same day shows the hardened one is worse, or when a
second dependency has to be held at a version because it crashes there. `onnxruntime` 1.29.0
was the first. Going back is two `FROM` lines.

---

## ADR-4: Withdrawn: how a cloud model is reached

**Accepted 2026-09-03, withdrawn 2026-11-30.**

LocalChat could once send a question that the local model declined to a cloud endpoint. That
conflicts with its premise that nothing leaves the machine, so the feature is gone, and there is
nothing left to decide about how to reach a provider.

**What still holds.** A cloud model, if one is ever reconsidered, is reached with a small HTTP
client for the OpenAI-compatible format, which the European providers and self-hosted servers
share. A library that adapts to every provider brought the AWS SDK into the image to reach
services LocalChat would never call.

---

## ADR-5: The database enforces workspace isolation

**Accepted 2026-09-29, completed 2026-10-25.** PostgreSQL's row-level security, with pgvector
0.8 or later.

**Decision.** Every transaction that touches a workspace table names its scope, and PostgreSQL
refuses the rows outside it, even when the application forgets to filter.

| Scope passed to `get_connection(scope=)` | What the transaction sees |
|---|---|
| One workspace | Its own rows. It runs as the role `localchat_scoped`, with `app.workspace_id` set |
| `ALL_WORKSPACES` | Every row, through a policy that checks an explicit flag. For installation-wide paths such as admin totals and the sync worker |
| None | Nothing |

- **The scope is passed explicitly.** A context variable was rejected: it is lost without an
  error between threads and in streams, so coverage would look complete and not be.
- **Two identities.** `PG_USER` owns the schema and is used at boot only. With `PG_APP_PASSWORD`
  set, every request runs as `localchat_app`, which owns nothing, so an SQL injection cannot
  run DDL, change roles or start a program. The policies are forced, so they bind the owner too,
  unless it is a superuser.
- **The roles are applied at every boot.** `pg_dump` does not carry roles, so a restored
  database would otherwise miss them. `PG_USER` therefore needs `CREATEROLE`.
- **The global tier is readable from every scope and writable from none.** A row belongs to it
  when it has no workspace and has `contributed_at` set.
- **Scoped vector search uses other index settings.** The filter runs after the index, which
  returned as few as 0 of 40 rows, so a scoped transaction sets an iterative scan and a wider
  search.

**What this commits to:** one schema for all workspaces, PostgreSQL as the second line of
defence, and an operator who may see every workspace. The last is the small-team assumption.

**What this rules out:** `BYPASSRLS` for the application, and a query without a scope. Tests hold
both: `tests/unit/test_layering_ratchets.py` keeps unscoped methods at zero, and
`tests/unit/test_all_workspaces_has_a_reason.py` asks a reason for every use of
`ALL_WORKSPACES`.

**Revisit when** the operator may not read workspace content. The installation-wide paths then
need an identity of their own, such as a second connection pool behind `get_connection()`.

---

## ADR-6: Answers come from a fixed pipeline

**Proposed 2026-10-01, amended 2026-11-30.**

**Decision.** LocalChat retrieves, then generates, in steps the code fixes. The model does not
decide what to retrieve next. A loop in which it does may be built as an experiment, off by
default, and ships only when the answer evaluation shows that it helps.

**Why.** There is no evidence that a loop answers better here. Every extra round is another full
inference on a local GPU, small local models are weak at calling tools, and a loop over
retrieved text gives an instruction planted in a document more chances to work.

**How the pipeline works today:**

- With RAG on, the planner splits a question of seven words or more into sub-questions when that
  helps. They are retrieved in parallel, so one cannot use what another found.
- The model may call tools only when retrieval found nothing.

**What this rules out:** the model choosing retrieval targets on the default path, a tool loop
without a hard cap, and calling a component an agent when it is not one.

**The experiment it allows:** retrieve, let the model judge whether the passages answer the
question, let it write one follow-up query, retrieve once more, answer.

**Revisit when** that experiment beats the pipeline on multi-step questions by a margin written
down beforehand. The evaluation (`tests/eval/answer_baseline.json`) has no set of such questions
yet, so that comes first. What else is open is in [the roadmap](ROADMAP.md).

---

## ADR-7: Four layers, held by contract

**Accepted 2026-10-23, completed 2026-10-25, extended to retrieval and tools 2026-12-23.**

**Decision.** Application code has four layers, and an import points down only.

| Layer | Does | Never does |
|---|---|---|
| Routes, `src/routes_fastapi/` | Parse, authorise with `deny()`, call one service, respond | Touch the database |
| Services, `src/services/` | The use cases, and what depends on who is asking beyond yes or no | Render HTTP |
| Repositories, `src/db/` | SQL, one class per aggregate, within the scope they are given | Decide who may see a row |
| Connection, `src/db/connection.py` | The pool, the scope and the transactions | |

**Why.** The worst findings of the security audit were access checks spread over handlers, each
right or wrong on its own. Every workspace route now shares one guard, and a handler that skips
the service cannot reach the database.

**What sits between services and repositories.** The packages that do the work follow the same
rule. From the top: `src/plugins/`; `src/tools/` and `src/connectors/`; `src/rag/` and
`src/memory/`. Two packages of one level do not import each other. Shared code such as
`src/hooks.py` and `src/monitoring.py` imports none of them, so a lower package can announce an
event or count a metric without reaching up.

**How it is wired.** `Database` is the pool holding the repositories (`db.users`,
`db.documents`). `src/routes_fastapi/_services.py` builds the services and hands them to a route
through `Depends`. No dependency-injection container is needed.

**How it is held.** `lint-imports` checks the contracts in `pyproject.toml`, and
`tests/unit/test_layering_ratchets.py` holds database access in routes, exceptions to the
contracts and import cycles at zero.

**Revisit when** a second front end, such as a command line, needs the same use cases. The
services are then its entry point too, and may have to leave the web process.

---

## ADR-8: LocalChat is an MCP server with one read-only tool

**Accepted 2026-12-23.**

**Decision.** `POST /mcp` serves the Model Context Protocol from the application itself. It
offers one tool, `search_documents`, to workspace API keys only.

**Why inside the application.** A separate server would need the application's secrets to do its
work, and could report itself healthy while no search works. A route has nothing to configure,
passes the same guard as every other route, and cannot be healthy while the application is not.

**Why keys only.** A key names one workspace. A user session can span several, and an
administrator's all of them, which is too much to hand to a program that acts on text it reads.

**Why one tool.** Searching is what LocalChat adds to an assistant that has its own model.
Answering would put a second, smaller model between the documents and the assistant.

**Why the SDK.** It costs eight packages. The protocol dropped its handshake in July 2026, and
clients of both kinds are in use; following that by hand is more code than the endpoint.

**What this rules out:** a tool that writes, and LocalChat calling its own functions over MCP.

**Revisit when** a real client needs something a search cannot give it, or clients stop
accepting a fixed key and require OAuth.

---

## Recording a new ADR

Add it here when a choice would otherwise be re-argued. State the decision in one sentence,
what it forecloses, and the condition that would reopen it. If you cannot name that condition,
the decision is not ready to be recorded.
