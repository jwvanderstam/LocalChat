# File Map

Where things live. One line per module in `src/`, `static/js/` and `scripts/`; update it in
the same commit when you add or remove one. Tests, migrations and docs are not listed:
their file names say what they cover. For more than a line, read the module.

## Application

| Module | Role |
|------|------|
| `app.py` | Entry point: starts Uvicorn, or hands it the app through `create_uvicorn_app()` |
| `src/app_fastapi.py` | `create_app()`: wiring only, no I/O, so tests can call it |
| `src/app_bootstrap.py` | `bootstrap_app()`: all startup I/O |
| `src/config.py` | Every setting; the only reader of the environment |
| `src/models.py` | Pydantic request and response models |
| `src/security_fastapi.py` | Tokens, `resolve_principal()`, rate limiting, CORS, security headers |
| `src/exceptions.py` | What the model side raises when it cannot answer |
| `src/monitoring.py` | Metrics, request timing, health |
| `src/hooks.py` | The hook bus and the scheduler |
| `src/ollama_client.py` | The Ollama client singleton: chat, embeddings, models |
| `src/gpu/backends.py`, `src/gpu_monitor.py` | GPU detection; per-GPU detail for the admin page |

## Routes: `src/routes_fastapi/`

Thin handlers: parse, authorise, call a service.

| Module | Routes |
|------|------|
| `_authz.py`, `_services.py` | `authorise()`, the workspace guard, and `may_read_metrics()`; the `Depends` provider for each service |
| `_body.py` | `read_body()`: a request body as a validated model, or a 400 naming the field |
| `_errors.py` | `answer_errors()`: a refusal with its status, any other failure as a logged 500 |
| `api_routes.py` | Chat (SSE) and status |
| `document_routes.py` | Upload, list, retire, purge |
| `memory_routes.py`, `longterm_memory_routes.py` | Conversations; long-term memories |
| `workspace_routes.py`, `gkb_routes.py` | Workspaces, members and API keys; the global knowledge tier |
| `auth_routes.py` | Sign-in and users |
| `connector_routes.py` | Connectors and the webhook receiver |
| `annotation_routes.py`, `feedback_routes.py` | Notes on chunks; answer ratings |
| `model_routes.py`, `settings_routes.py` | Ollama models; settings, health, metrics, logs |
| `mcp_routes.py` | A workspace as an MCP server (ADR-8) |
| `docs_routes.py`, `web_routes.py` | These documents as an API; the pages |

## Services: `src/services/`

The rules that depend on the caller (ADR-7). One module per aggregate: `annotations`,
`connectors`, `contributions`, `conversations`, `documents`, `feedback`, `memories`,
`users`, `workspaces`. Besides those:

| Module | Role |
|------|------|
| `chat.py` | A chat turn: context, planning, memory, the answer, persistence |
| `search.py` | The passages behind the MCP tool |
| `passwords.py` | Hashing and checking |
| `admin_stats.py`, `logs.py` | What the settings page and the log viewer show |
| `errors.py` | `ServiceError`: a refusal with its status and a message safe to send |

## Database: `src/db/`

All SQL. One repository per aggregate, held on `Database`: `annotations`, `connectors`,
`contributions`, `conversations`, `documents`, `feedback`, `memories`,
`tokens` (revoked sessions), `users`, `workspace_keys`, `workspaces` (members included).

| Module | Role |
|------|------|
| `connection.py` | The pool, and `get_connection(scope=)`, which applies the workspace scope (ADR-5) |
| `schema.py` | Runs the migrations in `migrations/versions/` at startup |

## Retrieval: `src/rag/`

| Module | Role |
|------|------|
| `processor.py` | `DocumentProcessor`: load, chunk, embed, store |
| `loaders.py`, `chunking.py`, `doc_type.py` | One loader per file type; chunking; type detection |
| `retrieval.py` | Hybrid search and ranking |
| `reranker.py`, `feedback_pipeline.py` | The cross-encoder; its fine-tuning from ratings |
| `reembed.py` | Embeds again, in the background, what another embedding model embedded |
| `planner.py` | Splits a question into sub-questions |
| `injection_flags.py` | Flags instruction-shaped text at ingest |
| `active_learning.py` | Suggests documents for questions answered poorly |
| `cache.py`, `web_search.py` | Embedding cache; optional web search |

## Other packages

| Module | Role |
|------|------|
| `src/tools/` | `executor.py` (the tool loop), `registry.py`, `builtin.py` |
| `src/plugins/` | `loader.py`, `manifest.py`, `services.py`: the [plugin contract](plugins.md) |
| `src/connectors/` | One connector per source, `base.py`, `registry.py`, `worker.py` (sync) |
| `src/memory/` | `extractor.py` and `retriever.py` for long-term memory |
| `src/cache/` | Redis or in-memory cache; `managers.py` picks one |
| `src/performance/batch_processor.py` | Parallel embedding |
| `src/docs/service.py` | The in-app documentation catalogue |

## Utilities: `src/utils/`

| Module | Role |
|------|------|
| `scope.py`, `workspace.py`, `caller.py` | The scope type; the request's workspace; who is calling |
| `sanitization.py`, `file_validation.py`, `body_limit.py` | Input cleaning and prompt fences; upload content checks; body size |
| `safe_fetch.py` | The only way to fetch a URL the app was given |
| `encryption.py` | Fernet for columns at rest |
| `logging_config.py`, `request_id.py` | Logging; request ids and the access log |
| `export.py`, `text.py` | Conversation export; a question's content words |

## Frontend

Pages are in `templates/`, scripts in `static/js/`, vendored libraries in `static/vendor/`.

| Module | Role |
|------|------|
| `chat.js`, `conversation.js`, `streaming.js`, `ui.js` | Chat: wiring, state, the SSE loop, pure rendering |
| `ingestion.js`, `models.js`, `docs.js` | The Documents, Models and Docs pages |
| `settings.js`, `settings-page.js`, `account.js`, `users.js`, `logs.js` | The Settings tabs |
| `auth.js`, `workspace.js`, `statusbar.js`, `confirm.js` | On every page: session, workspace switcher, status, confirmation |

## Scripts

| File | Role |
|------|------|
| `scripts/eval_retrieval.py` | Scores retrieval; `retrieval-gate` runs it |
| `scripts/eval_answers.py`, `scripts/eval_review.html` | Scores answers on a private corpus; the offline review page |
| `scripts/eval_models.py` | Compares embedding models and rerankers on a private question set |
| `scripts/bench_concurrency.py` | Load against `/api/chat` |
| `scripts/mutation_gate.py` | The nightly mutation gate |
| `scripts/smoke_mcp.py` | Proves the MCP endpoint of a running stack |
| `scripts/session-status.sh` | `git session-status` |
| `scripts/scaleway/` | Deploying to Scaleway and tearing it down: [guide](../../docs/DEPLOYMENT_SCALEWAY.md) |

## Tests

`tests/unit/` needs no services, `tests/integration/` drives the app and Postgres,
`tests/e2e/` a browser, `tests/perf/` the event loop. `tests/eval/` holds the retrieval
cases and baselines, `tests/utils/` the shared helpers. See [testing.md](testing.md).
