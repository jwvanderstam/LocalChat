# File Map

Full module index for LocalChat. **Keep this current** — update in the same commit when adding or removing a file.

| File | Role |
|------|------|
| `app.py` | Entry point; `main()` + `create_uvicorn_app()` for dev/prod (FastAPI + Uvicorn) |
| `src/app_fastapi.py` | `create_app()` — FastAPI factory, pure wiring only (no I/O); safe to call in tests |
| `src/app_bootstrap.py` | `bootstrap_app(app)` — all startup I/O (Ollama, DB, caching, plugins, connectors, the core scheduler with the weekly reranker fine-tune as its first subscriber) plus `_clear_upload_staging()`, which removes staged uploads an interrupted ingest left behind; called from `app.py` only |
| `src/config.py` | All configuration constants, loads `.env` |
| `src/models.py` | Pydantic request/response models |
| `src/security_fastapi.py` | JWT (`PyJWT`), rate limiting (`slowapi`), CORS (Starlette middleware), `setup_security_headers()` (CSP + nosniff + referrer + framing + HSTS); `resolve_principal()` — the one place a caller is identified: decode, fail-closed revocation, and the role read from the database |
| `src/monitoring.py` | `MetricsCollector`, `export_prometheus_metrics`, `get_metrics`; `record_llm_usage` — per-call token counters labelled by model and path only; `MetricsMiddleware` (ASGI) for request timing; `compute_health_status` — live-probes the database through the pool (5 s TTL) rather than echoing a boot-time flag |
| `src/ollama_client.py` | `OllamaClient` singleton — chat (stream + non-stream), embedding, model CRUD, vision, GPU info; `estimate_model_footprint()`; TTL-cached model list (60 s) and running models (5 s) |
| `src/gpu/__init__.py` | GPU package — re-exports `GpuBackend`, `detect`, and backend classes |
| `src/gpu/backends.py` | `GpuBackend` Protocol + `NvidiaBackend`, `AmdBackend` (stub), `AppleBackend`, `CpuBackend`; `detect(force)` factory |
| `src/gpu_monitor.py` | `GpuMonitor` — NVIDIA/AMD detection via `nvidia-smi`/`rocm-smi`, TTL 30 s (per-GPU detail for admin dashboard) |
| `src/exceptions.py` | `LocalChatException` hierarchy (`OllamaConnectionError`, `DatabaseConnectionError`, `DocNotFoundError`, etc.) + `EXCEPTION_STATUS_CODES` |
| **Routes** | |
| `src/routes_fastapi/api_routes.py` | Chat (SSE), status — HTTP plumbing only; delegates business logic to `src/services/chat.py` |
| `src/services/chat.py` | Chat business logic: context retrieval, RAG, planning, memory, the user's model override, message persistence; `ChatService`, which the chat route gets by `Depends` so it never holds the database |
| `src/services/users.py` | `UsersService` — sign-in, sign-out, `/users/me`'s identity, the admin's user and membership management, and changing your own password. Holds the rules a guard cannot express: the last administrator, the last owner of a workspace, and proving the current password |
| `src/services/annotations.py` | `AnnotationsService` — add, list per chunk (a chunk outside the scope reads as not found before any annotation is fetched) and retire |
| `src/services/connectors.py` | `ConnectorsService` — a connector spends only its creator's token (`user_id` refused in config), `local_folder` needs a global admin at creation and every config change, a config is validated by its own class, and the registry follows the database. `OAuthAccountsService` — store, inspect and remove a user's provider tokens |
| `src/services/contributions.py` | `ContributionsService` — contribute (refused whole when the workspace or any document is missing), withdraw, list |
| `src/services/conversations.py` | `ConversationsService` — paging (with `total`/`has_more`), reading, renaming, the document filter, retiring and purging conversations, each with the scope the route's guard authorised. Sending a message is `chat.py`'s |
| `src/services/documents.py` | `DocumentsService` — listing, statistics, chunk context, retiring and purging documents, each with the scope the route's guard authorised; a database that cannot answer becomes a 503 `ServiceError`. Upload and ingest stay in `DocumentProcessor` |
| `src/services/workspaces.py` | `WorkspacesService` — workspaces, members and API keys. Decides what depends on the caller once the route's `deny()` has admitted them: which workspaces they are shown, who owns one they create, whose name a retirement or revocation records, and the last-owner refusal |
| `src/services/feedback.py` | `FeedbackService` — record a rating and credit or debit its chunks, statistics, and the reranker's versions: list, promote, roll back, retrain |
| `src/services/memories.py` | `MemoriesService` — listing, batch extraction (one failed conversation never abandons the rest) and retiring long-term memories, each with the scope the route's guard authorised |
| `src/services/passwords.py` | Password hashing and checking (Werkzeug PBKDF2-SHA256); every check costs one hash, so timing does not reveal which usernames exist. Its own module so `security_fastapi` can use it without an import cycle |
| `src/services/search.py` | `SearchService` — the fenced passages behind the MCP tool; says when they are weak, and refuses to report an embedding failure as "no match" |
| `src/services/errors.py` | `ServiceError` — a refusal carrying the status and a message safe to send; routes map it in one line |
| `src/services/logs.py` | Reads the tail of the log file back for the admin log viewer; parses both JSON and text lines |
| `src/routes_fastapi/document_routes.py` | Document upload, delete, list; SSE progress stream |
| `src/routes_fastapi/model_routes.py` | Ollama model list, pull, delete, active-model management |
| `src/routes_fastapi/memory_routes.py` | Conversation CRUD, export, document-filter endpoints |
| `src/routes_fastapi/longterm_memory_routes.py` | Long-term memory CRUD and manual trigger endpoints |
| `src/routes_fastapi/settings_routes.py` | Settings, admin ops; `/api/health`, `/api/metrics`, `/api/metrics.json`, `/api/logs` (admin log viewer) |
| `src/services/admin_stats.py` | `gather_admin_stats()` and its parts: document totals, caches, health, system info, metrics for the settings page and `/api/settings/stats`; each part degrades on its own |
| `src/routes_fastapi/workspace_routes.py` | `GET/POST /api/workspaces`, `GET/PUT/DELETE /api/workspaces/{id}`, active, switch |
| `src/routes_fastapi/gkb_routes.py` | `POST /api/workspaces/{id}/contribute` (global admin), `DELETE /api/workspaces/{id}/contributions` (ws:owner), `GET /api/gkb/documents` (admin) |
| `src/routes_fastapi/feedback_routes.py` | `POST /api/feedback`, `GET /api/feedback/stats` |
| `src/routes_fastapi/connector_routes.py` | Connector REST API + webhook receiver; `GET /api/connectors/available` |
| `src/routes_fastapi/auth_routes.py` | `POST /api/auth/login` (issues the session cookie), logout, user management incl. per-user workspace membership (admin), self-service: `GET /api/users/me`, password change |
| `src/routes_fastapi/oauth_routes.py` | OAuth2 flows for Microsoft (`/api/oauth/microsoft/*`) and Google (`/api/oauth/google/*`); the pending-authorization store binds each `state` to the user who started it, expires it, and carries its PKCE verifier |
| `src/routes_fastapi/annotation_routes.py` | Annotation CRUD (`POST /api/annotations`, `GET /api/chunks/{id}/annotations`, `DELETE /api/annotations/{id}`) |
| `src/routes_fastapi/docs_routes.py` | Repo-docs API: `GET /api/repo-docs`, `GET /api/repo-docs/{slug}`, `GET /api/repo-docs/{slug}/fragments/{fragment_slug}` — serves `DocsService` (`src/docs/service.py`) |
| `src/routes_fastapi/mcp_routes.py` | `POST /mcp` — a workspace as a Model Context Protocol server (ADR-8): one read-only tool, `search_documents`, for workspace API keys only; the protocol is the `mcp` SDK's |
| `src/routes_fastapi/web_routes.py` | Serves the frontend SPA and static assets |
| `src/routes_fastapi/_services.py` | FastAPI providers for the services (one per service, from `annotations_service` to `workspaces_service`, `chat_service` included) — the one place a route module reads the database; a handler asks for a service with `Depends` and never holds the database (ADR-7) |
| `src/routes_fastapi/_authz.py` | `deny()` — wraps `check_workspace_access` in the route layer's JSON envelope; shared by every workspace-scoped router |
| **RAG** | |
| `src/rag/processor.py` | `DocumentProcessor` — ingest orchestration (load → chunk → embed → store); holds a `Loader`, a `Chunker` and a `Retriever` and delegates their public methods |
| `src/rag/retrieval.py` | `Retriever` — hybrid search — independent semantic (pgvector) + lexical (Postgres tsvector/GIN) arms, weighted blend in which a chunk only the lexical arm found carries its real similarity; `retrieve_context(filename_filter=, knowledge_scope=)` — `local`/`global`/`hybrid` over the workspace and global tiers |
| `src/rag/chunking.py` | `Chunker` — overlapping chunking, preserves table structure |
| `src/rag/loaders.py` | `Loader` — multi-format document loading |
| `src/rag/injection_flags.py` | `scan()`: five kinds of instruction-shaped text, run over every chunk at ingest; the kinds found are stored in `documents.metadata.injection_flags` and shown on the Documents page. A heuristic; never blocks |
| `src/rag/active_learning.py` | `suggest_documents()` — knowledge-gap topic suggestions from low-confidence queries |
| `src/rag/planner.py` | `QueryPlanner` — splits a query into sub-questions (`QueryPlan`); a plan with more than one is retrieved per sub-question in parallel |
| `src/rag/doc_type.py` | `DocType` enum, `DocTypeClassifier`, `ChunkerRegistry` |
| `src/rag/reranker.py` | `RerankerModel` singleton; fine-tuned cross-encoder with base fallback |
| `src/rag/feedback_pipeline.py` | Weekly export + cross-encoder fine-tune; `promote_model`, `rollback_model` |
| `src/rag/cache.py` | Embedding vector cache |
| `src/rag/web_search.py` | Optional DuckDuckGo integration |
| **Database** | |
| `src/db/schema.py` | `migrate()` — runs the Alembic chain to head, which owns the whole schema; raises on failure, accepts a database newer than the code |
| `src/db/connection.py` | psycopg3 pool; `initialize()` creates the database if missing, migrates it and opens the pool; `get_connection(scope=)` switches a workspace-scoped transaction into `localchat_scoped` with the iterative HNSW scan (ADR-5); `_apply_scoped_role()` re-creates that role and its grants at every boot, because `pg_dump` never carries a role |
| `src/db/documents.py` | `DocumentsRepository` — document/chunk CRUD; `search_similar(filename_filter=, global_tier=)`, `search_lexical(global_tier=)` and `similarity_for_chunks`; held as `Database.documents` |
| `src/db/conversations.py` | `ConversationsRepository` — persistent conversation history; `count` (paging); `document_filter`/`set_document_filter`; held as `Database.conversations` |
| `src/db/memories.py` | `MemoriesRepository` — long-term memory CRUD + vector search, one scoped transaction per workspace; held as `Database.memories` |
| `src/db/feedback.py` | `FeedbackRepository` — `answer_feedback` + `chunk_stats` CRUD and reranker versions; held as `Database.feedback` |
| `src/db/workspace_keys.py` | `WorkspaceKeysRepository` — workspace API keys: create/resolve/list/revoke; sha256-hashed, prefix-indexed; held as `Database.api_keys` |
| `src/db/workspaces.py` | `WorkspacesRepository` (workspace CRUD with doc/conversation counts) and `WorkspaceMembersRepository` (memberships; refuses the last owner inside its own transaction); held as `Database.workspaces` and `Database.members` |
| `src/db/contributions.py` | `ContributionsRepository` (`Database.contributions`) — the contribution transactions, on an unscoped connection: copy a workspace's documents and chunks into the global tier (upsert per filename + source project), archive them, list them with provenance |
| `src/db/connectors.py` | `ConnectorsRepository` — connector CRUD, sync log, `retire_document_by_filename`; held as `Database.connectors` |
| `src/db/users.py` | `UsersRepository` — the `users` table's SQL: create, read, update, retire, purge. No rules; held as `Database.users` |
| `src/db/oauth_tokens.py` | `OAuthTokensRepository` — Fernet-encrypted OAuth token storage; held as `Database.oauth_tokens` |
| `src/db/tokens.py` | `RevokedTokensRepository` — the JWT revocation deny-list (`revoked_tokens` table); held as `Database.tokens` |
| `src/db/annotations.py` | `AnnotationsRepository` — annotation CRUD; held as `Database.annotations` |
| **Migrations** | |
| `alembic.ini` | Alembic configuration — script_location, logging |
| `migrations/env.py` | Alembic environment — connects as the schema's owner with the app's own settings (`PG_SSLMODE` included); applies alembic.ini's logging only on the command line |
| `migrations/versions/0001_baseline.py` | The base tables, as they stood when Alembic was adopted |
| `migrations/versions/0002_early_additive_columns.py` | Adds conversations/documents/messages early columns |
| `migrations/versions/0003_workspace_columns.py` | Adds workspace_id FK to documents, conversations, memories, answer_feedback |
| `migrations/versions/0004_documents_language_ingest_source.py` | Adds documents.language, last_ingested_at, source_id |
| `migrations/versions/0005_document_soft_delete.py` | Adds documents.deleted_at, deleted_by; document_chunks.deleted_at |
| `migrations/versions/0006_cw2a_conversations_soft_delete.py` | Adds conversations.deleted_at, deleted_by |
| `migrations/versions/0007_cw2b_users_soft_delete.py` | Adds users.deleted_at, deleted_by |
| `migrations/versions/0008_cw2c_workspaces_soft_delete.py` | Adds workspaces.deleted_at, deleted_by |
| `migrations/versions/0009_cw2d_memories_soft_delete.py` | Adds memories.deleted_at, deleted_by |
| `migrations/versions/0010_cw2e_annotations_soft_delete.py` | Adds annotations.deleted_at, deleted_by |
| `migrations/versions/0011_cw2f_connectors_soft_delete.py` | Adds connectors.deleted_at, deleted_by |
| `migrations/versions/0012_hybrid_search_tsvector.py` | Adds the tsvector column + GIN index backing the lexical arm of hybrid search |
| `migrations/versions/0013_documents_unique_filename_workspace.py` | Enforces one live document per (filename, workspace_id) |
| `migrations/versions/0014_rbac1_backfill_workspace_members.py` | Backfills workspace_members — admins own every live workspace, other users get editor on the default one |
| `migrations/versions/0015_workspace_api_keys.py` | Adds workspace_api_keys — scoped, revocable credentials for programmatic workspace access |
| `migrations/versions/0016_connectors_created_by.py` | Adds connectors.created_by — the only source of the identity whose OAuth token a connector may spend |
| `migrations/versions/0017_p21b_row_level_security.py` | Row-level security on the seven workspace-owned tables plus the three that inherit a workspace through a parent, keyed on a transaction-local `app.workspace_id`. Creates the `localchat_scoped` NOLOGIN role, because RLS does not apply to a superuser or a table's owner — without a role to switch into, every policy is inert while every test of it passes |
| `migrations/versions/0019_gkb1_global_knowledge.py` | The global tier — `documents.contributed_at`/`contributed_by`/`archived_at`/`source_project_id`/`outcome`/`sector`, a CHECK that a contributed document has no workspace, and `localchat_global_read`: a `FOR SELECT` policy on `documents` and `document_chunks` that lets a scoped transaction read the tier and write none of it |
| `migrations/versions/0021_s2_app_role_transition_policy.py` | A transition policy on the ten RLS tables, matching `current_user = 'localchat_app'` by name so it survives a dump into a cluster without the role. Keeps unscoped paths working once requests run as a non-owner. Dropped by 0023 |
| `migrations/versions/0022_qp5_all_workspaces_policy.py` | The explicit all-workspaces flag. A policy on the ten RLS tables admits a transaction with `app.all_workspaces = on` (set by `get_connection(scope=ALL_WORKSPACES)`), for any role but `localchat_scoped`. Changes nothing while 0021 exists; it is what installation-wide paths stand on once 0021 goes |
| `migrations/versions/0023_qp5_force_row_level_security.py` | Drops 0021's transition policy and forces row-level security on the ten tables, so nothing but a superuser reads them without naming a workspace or the all-workspaces flag. A later migration writing these tables as the owner must set the flag first |
| `migrations/versions/0024_users_tokens_valid_after.py` | `SECURITY.md` item 13: adds `users.tokens_valid_after`, written by a password change; `users.get_role` refuses a token whose `iat` is earlier |
| `tests/unit/test_password_change_ends_sessions.py` | Item 13 — a password change (own or an admin reset, not an email change) writes `tokens_valid_after`, the guard hands the token's `iat` to `users.get_role` (the epoch when it has none), and the caller gets a new session issued no earlier than the change |
| `tests/integration/test_password_change_ends_sessions.py` | Item 13 against Postgres — a session from before the change is refused after it, own change or admin reset; the session the change returns is admitted; another user's sessions and a change without a password end nothing |
| `tests/unit/test_admin_user_bodies_are_validated.py` | Creating, updating and granting refuse a body of the wrong type or value with a 400 before anything is written, null clears only the email, and the rule counts active admins: the last active one cannot be deactivated beside a deactivated one |
| `tests/unit/test_annotation_body_is_validated.py` | Creating an annotation refuses a `conversation_id` that is not a canonical UUID with a 400 before any lookup or write; a well-formed one is looked up |
| `tests/integration/test_admin_count_is_of_active_admins.py` | Against Postgres: the active-admin count moves with deactivation and retirement, the live count the bootstrap admin reads does not, and the string `"false"` is stored as false, the bypass the strict body closes |
| `tests/integration/test_access_ends_with_the_account.py` | Against Postgres: a deactivated or retired member has no workspace role, nor does a member of a retired workspace; a deactivated admin has no global role; a retired workspace's API key resolves to nothing. Each beside its permitted case |
| `tests/integration/test_app_role_is_not_owner.py` | S2 and option B against Postgres: the real boot leaves requests running as a non-superuser `localchat_app` that cannot `COPY ... PROGRAM` or run DDL; a transaction naming no scope sees no rows (0023), the all-workspaces flag sees every row (0022), and a scoped transaction sees only its workspace |
| `tests/unit/test_active_workspace_is_authorised.py` | `GET /api/workspaces/active` and `POST /api/workspaces/switch` refuse a workspace the caller is not a member of, beside a member who is admitted; both used to return any named workspace, its system prompt included |
| `tests/unit/test_app_role_split.py` | S2's decisions on a scripted cursor: the password travels only as a composed literal, a role with owner powers stops the boot before any grant, and the switch happens only with `PG_APP_PASSWORD` set |
| `migrations/versions/0020_gkb2_contribution_identity.py` | A live contribution is unique per `(filename, source_project_id)` — two projects may share a filename, re-contributing updates in place; 0013's index narrowed to non-contributions; adds `documents.archived_by` |
| `migrations/versions/0018_p21b_grant_scoped_role.py` | `GRANT localchat_scoped TO CURRENT_USER` — `SET ROLE` needs membership with `SET`, which a managed database's application identity does not get by creating the role. Compose connects as `postgres`, a superuser, so without this the stack would have worked by accident |
| `tests/unit/test_layering_ratchets.py` | Four numbers that may only go down: database access in route modules outside `_services.py`, the forbidden contract's exceptions, and module import cycles found with grimp. Fails if one rises, and asks for the constant to be lowered when one falls. The fourth: repository methods touching an RLS table on an unscoped connection |
| `tests/unit/test_connectors_service.py` | QP-4 / CONN-1 — the order the connector rules apply in (`user_id` in config before the admin check, the admin check only for an admin-only type, an invalid config writing nothing), the creator bound as owner, the registry following the database, and an OAuth account's status |
| `tests/unit/test_feedback_annotations_contributions_services.py` | QP-4's last aggregate — a rating credits or debits its chunks by sign, retraining promotes only a better model, a chunk outside the scope reads as not found, a contribution is refused whole, and the workspace's suggestions are read in the scope |
| `tests/unit/test_conversations_service.py` | `ConversationsService` computes `has_more` from the page it got, lists and counts in the same scope, passes the scope to every call, and records who retired what |
| `tests/unit/test_documents_service.py` | `DocumentsService` hands the authorised scope to every repository call unchanged (a chunk's neighbours too), records who retired what, and turns an unavailable database into a 503 |
| `tests/unit/test_memories_service.py` | `MemoriesService` passes the scope to every call, records who retired what, counts an extraction batch across conversations, and skips a failed or vanished conversation without abandoning the rest |
| `tests/unit/test_search_service.py` | What an assistant is told when retrieval finds something, little, or nothing, and that a failed embedding is an error rather than an empty result |
| `tests/unit/test_mcp_routes.py` | `POST /mcp` — a key is admitted for its own workspace; no key, a session (an admin's too), a foreign workspace and a browser are refused; the rate limit holds and searches take only their own few threads; bad arguments and failures reach the assistant as errors that leak nothing |
| `tests/integration/test_mcp_endpoint.py` | A real MCP client against a running LocalChat and Postgres, in both protocol generations: the passage and its source, one workspace per key, a revoked key |
| `scripts/smoke_mcp.py` | Proves the MCP endpoint of a running stack with a real client; `security-smoke` runs it through nginx, without and then with a model server |
| `tests/unit/test_workspaces_service.py` | `WorkspacesService`'s caller-dependent decisions: a member sees their own workspaces and an admin all of them (the role read from the database), the creator becomes owner and `anonymous` records nobody, the last owner is a 409 with a constant message |
| `tests/unit/test_chat_knowledge_scope.py` | `ChatRequest.knowledge_scope` (local by default), a workspace API key refused `global`/`hybrid` before any retrieval, the tier threaded to retrieval, and each source naming its tier |
| `tests/unit/test_frontend_knowledge_scope.py` | GKB-3 in the chat under node — the tier selector restored and sent, and a contribution never folded into a workspace document sharing its filename |
| `tests/unit/test_global_knowledge_retrieval.py` | `knowledge_scope` `local`/`global`/`hybrid` read the right tier through the caller's scope; a global and a workspace chunk sharing a filename both survive; a document filter keeps `hybrid` local; the SQL each tier sends |
| `tests/unit/test_frontend_gkb_contribution.py` | The Documents page shows the contribute and withdraw controls only when `/api/users/me` says so (hidden by default, and without an active workspace), selectors only for a contributor, and the "shared globally" tag on exactly the shared document |
| `tests/unit/test_gkb_contribution_routes.py` | Contributing needs a global admin even from a workspace owner, a workspace API key is refused, a malformed selection never reaches the database; withdrawing needs only ws:owner |
| `tests/unit/test_db_contributions.py` | `ContributionsRepository` against a scripted cursor: a refused contribution writes and commits nothing, each document is reported from its own statements, and every write names its workspace |
| `tests/integration/test_gkb_contribution.py` | Against Postgres: the copy carries chunks and embeddings, re-contributing updates in place, two projects share a filename, a foreign document refuses the whole contribution, archiving removes it from what another workspace reads under RLS, and a workspace's own document list tags what it shares, read under its own scope |
| `tests/unit/test_scoped_connection.py` | `get_connection(scope=<workspace>)` issues the role switch, binds the workspace as a parameter, and sets the iterative HNSW scan; `ALL_WORKSPACES` sets `app.all_workspaces` and switches no role, `None` issues nothing; an autocommit connection and an empty workspace are refused |
| `tests/integration/test_row_level_security.py` | The IVP for 0017 — an unscoped transaction sees zero rows from all ten protected tables, a foreign scope sees zero, and the owning scope sees its own. Creates and migrates its **own** database. Also P2-1b-iii's end-to-end proof: the application's own `get_connection(scope=)` runs as `localchat_scoped` and hides a foreign workspace from a query with no WHERE clause, a table added later is granted to the role at the next boot, and a scoped vector search over 10k chunks still returns its full `top_k`. And 0019's: a scoped transaction reads only the live contribution (not an orphan or an archived one), cannot update, delete or insert global rows, sees nothing unscoped, and `retrieve_context` returns each tier through the application. And 0022's: without the flag a role neither 0017 nor 0021 admits sees nothing, with it every workspace; the flag cannot widen a `localchat_scoped` transaction, and ends with its transaction. And 0023's: the transition policy is gone and RLS is forced on all ten |
| `CONTRIBUTING.md` | QP-8's release policy (semver, a security fix released within 7 days, a hand-written changelog) and QP-9 — which paths are security-critical, and the review a separate agent session gives a change to them before it merges: the checklist, what the review is and is not, where findings go |
| `static/security.txt` | RFC 9116, served at `/.well-known/security.txt`: GitHub private reporting and email. Its `Expires` must stay under a year out and is renewed by hand |
| `tests/unit/test_security_txt.py` | `security.txt` is served as text without a session, names both channels, and fails 30 days before its `Expires` lapses |
| `CHANGELOG.md` | Notable changes per release; starts at v3.0.0-beta.1, earlier work is in the commit history |
| `docs/README.md` | Documentation index — Diátaxis quadrants; the map every other doc is reached from |
| `docs/CONFIGURATION.md` | Configuration reference — every env var, default and effect (lifted out of README) |
| `docs/MIGRATIONS.md` | Migration docs — how to apply, write, and roll back |
| `tests/integration/test_object_authorization_over_the_wire.py` | A plain user holding workspace A addresses workspace B's objects over HTTP against a real Postgres, and every route must refuse. The route list is derived from `app.openapi()` (not `app.routes`, which this FastAPI version leaves unflattened as `_IncludedRouter` with `path=None`), an unclassified path parameter fails rather than silently dropping its routes, and the fixture proves its own objects are reachable by their owner — a 404 is a pass here, so an empty fixture would be a perfect green run testing nothing. Runs as an editor and as an owner of A, and probes ids named in a body or header beside a control with the caller's own |
| `tests/unit/test_all_workspaces_has_a_reason.py` | Every function in `src/` and `plugins/` passing `ALL_WORKSPACES` (bare or as `scope.ALL_WORKSPACES`) has a recorded reason that holds for every caller; a new use without one fails, so does a reason whose use is gone, and so does importing it under another name. A comparison on the scope is not a use |
| `tests/integration/test_malformed_ids_are_not_server_errors.py` | Every object route of the authorisation matrix, given `not-a-uuid` and a number past bigint, answers below 500: a malformed UUID path id is a 422 (`UuidId` in `src/models.py`), one well-formed but absent still reaches the database as a 404, and a malformed `X-Workspace-ID` is the guard's 400. |
| `tests/integration/test_similarity_for_chunks.py` | `similarity_for_chunks` against Postgres — the cosine of a chunk in scope, nothing for another workspace's chunk or a retired document's (only the join on `documents.deleted_at` excludes those) |
| `tests/integration/test_chunk_statistics_scope.py` | Document statistics count and sample only the caller's workspace's live chunks, with a second workspace and a retired document beside it |
| `tests/integration/test_migrations_apply.py` | The migration chain builds the schema on an empty database, lands on the single head, and a second run does nothing; the boot raises when it fails and accepts a newer schema |
| `tests/integration/test_set_local_scope_mechanism.py` | P2-1b's precondition, made executable — a transaction-local scope plus RLS returns zero rows when unset, does not survive `COMMIT`, and is not inherited by the next transaction; the properties `hnsw.ef_search` lacks |
| `tests/integration/test_list_params_survive_vector_adapters.py` | A `list[str]` query parameter reaches Postgres intact: the document filename filter, `source_ids`, and a bare `= ANY(%s)` |
| `tests/integration/test_connector_delete_scope.py` | The real `SyncWorker` against Postgres: an attacker's connector deleting a filename retires nothing outside its workspace, the owning connector still retires what it ingested, and naming another workspace's connector id changes nothing there |
| `docs/OPERATIONS.md` | Backup/restore/maintenance runbook |
| `docs/ROADMAP.md` | What is open, what is parked and what would reopen it, and the accepted debt |
| `docs/history/ROADMAP_V3.md` | The v3 plan as it was worked, up to v3.9.0: every ticket with its outcome; ticket ids in the code point here |
| `docs/history/SECURITY_REGISTER.md` | The findings of the October 2026 audit and review with where each fix landed, and the accepted risks since resolved |
| `docs/WORKSPACE_API_KEYS.md` | How to give a chatbot/n8n bridge scoped access to one workspace — create, use, revoke, and why the scope cannot be overridden |
| `docs/MCP.md` | How-to: search a workspace from Claude Code, LM Studio or another MCP client, and when passages leave the machine |
| `docs/n8n-discord-setup.md` | How-to: a Discord bot through n8n to `/api/chat` — Header Auth with a workspace API key, the SSE response parsed as text, the usual pitfalls |
| `docs/bugreport-n8n-localchat.md` | What broke wiring up that first external client — two configuration errors and a validation 422 that surfaced as 500 (fixed in #256) |
| `docs/history/AUTH_PLAN.md` | Authentication build plan — AUTH-1..4: local login, Users screen, OIDC (Entra/Google), then deleting the bypasses |
| `docs/history/REMEDIATION_PLAN.md` | The September 2026 external security audit's findings register (C1–C4, H1–H4, M1–M8), the P0/P1/P2 plan, and the decisions D1–D7 — committed after v3.1.0 shipped every P0 and P1, with a banner mapping each row to where it landed and what is still open (P2, the §4.1 docs sweep) |
| `docs/history/PRODUCTION_PLAN.md` | Production-hardening plan from the 2026-08-04 external audit — TQ/SEC tickets and the exit criteria ROADMAP Sprints 8–12 queue behind |
| `docs/DEPLOYMENT_SCALEWAY.md` | Deploying the stack on Scaleway — the choices and what would change them, the steps, cost control, rate limiting behind the edge, and what is not verified yet |
| `docs/history/DEPLOYMENT_LOG.md` | One entry per deployment session — what was done, what it found that the plan did not predict, and what it cost. Exists because the stack is ephemeral, so nothing in the account is evidence afterwards. **No secret value may ever appear in it**; incidents are recorded by what happened, not by what leaked |
| `docs/COST_KILL_SWITCH.md` | The emergency brake on Scaleway spend — why it deletes rather than stops, what bills and at what rate, what the sweep deliberately leaves alone, and how to verify the burn stopped |
| `docs/ADR.md` | Architecture Decision Records — what holds today and why, what each rules out, and the condition that would reopen it |
| `docs/PERMISSIONS.md` | Route permission matrix — every route's minimum role, read from source, plus the public allowlist with reasons |
| `docs/SCHEMA.md` | Database schema reference + ER diagram |
| `docs/TROUBLESHOOTING.md` | Common issues and fixes |
| `docs/history/LESSONS_LEARNED.md` | Chronological architecture/decision history, built from `git log` and the v3 roadmap |

| `docs/history/ROADMAP_LOG.md` | Dated notes on how the roadmap changed — sprint completions, re-orderings, tickets added or re-scoped — moved out of ROADMAP verbatim (P2-7) |
| `docs/SETTINGS.md` | Per-RAG-parameter descriptions — source of truth for `templates/settings.html`'s help text via `DocsService` |
| **Tools** | |
| `src/tools/executor.py` | Ollama tool-call loop (multi-turn until final response) |
| `src/tools/registry.py` | Tool registration with JSON schemas |
| `src/tools/builtin.py` | Built-in tools: document search, calculator, datetime |
| `src/tools/plugin_loader.py` | Loads `.py` plugins from `plugins/` at startup; one with `setup(services)` gets its manifest validated, its services built and its hooks subscribed, one without loads as legacy. A failing plugin is disabled alone, with any tool it registered removed; unloading also ends its subscriptions |
| `src/plugins/manifest.py` | `read_manifest()`: `PLUGIN_SCOPE`, `PLUGIN_MIN_ROLE`, `PLUGIN_HOOKS` (checked against the catalogue), `PLUGIN_CONFIG`; `PLUGIN_CONTRIBUTES` must be False. Raises `ManifestError` |
| `src/plugins/services.py` | The handles a plugin's `setup()` receives: `retrieval` (the request's workspace only, tier capped by the manifest), `llm.embed`, `config`, `identity` (read only), `tools.register` (refuses a taken name) |
| `src/plugins/hooks.py` | `HookBus` (`subscribe`/`unsubscribe` per owner, `emit` skipping a subscriber that raises), `Scheduler` (one daemon thread emitting `on_scheduler_tick`), the `HOOKS` catalogue and the `hook_bus` singleton |
| `src/plugins/__init__.py` | `build_services()` — types the plugin's settings from `PLUGIN_<PLUGIN>_<KEY>` and assembles its handles |
| `tests/fixtures/plugins/_echo.py` | The reference plugin: one `echo` tool calling every service, a function for every hook, a setting. The core's fixture, never loaded in an installation |
| `tests/unit/test_echo_contract.py` | The reference plugin through the real loader and tool loop: its tool sees the request's workspace, caller and settings, a workspace API key is refused the global tier, every hook reaches it, and unloading ends its tool and subscriptions |
| `tests/unit/test_hook_bus.py` | A raising subscriber skipped while the next runs, a copy of the payload each, unknown hooks refused, numbered ticks that stop; the loader subscribing a plugin's declared hooks, once across a reload, never for a failed setup, and unsubscribing on unload; the exact payloads of an ingest (new and replaced, none on failure) and of a permitted tool, none for a refused one |
| `tests/unit/test_plugin_contract.py` | The manifest (every malformed field refused by name), each handle (retrieval reads the request's workspace and refuses a tier beyond its reach or a key's), the executor hiding and refusing a tool below its role, the loader disabling one plugin alone and removing its half-registered tools, and the guard recording who it admitted |
| `tests/unit/test_get_caller.py` | `get_caller()` directly, for what the workspace guard never records: no role, a role or user id that is not a string, a truthy `via_api_key` that is not `True`. Written against the nine mutants the nightly gate found surviving since PC-1 |
| `plugins/README.md` | Plugin authoring guide |
| **Memory / Performance** | |
| `src/memory/extractor.py` | Extracts memorable facts from the user's own turns — never the assistant's, which retrieved documents shape |
| `src/memory/retriever.py` | `MemoryRetriever` — vector-searches memories, injects top-K into LLM prompt |
| `src/performance/batch_processor.py` | `BatchEmbeddingProcessor` — parallel batch embedding |
| **Cache** | |
| `src/cache/__init__.py` | `CacheBackend` ABC, `MemoryCache`, `RedisCache`, `create_cache_backend()` factory |
| `src/cache/managers.py` | Cache manager selecting Redis/in-memory backend by config |
| **Docs** | |
| `src/docs/service.py` | `DocsService` — loads a fixed catalogue of repo markdown files (`CLAUDE.md`, `.claude/rules/*.md`, `docs/*.md`, `README.md`, `SECURITY.md`), splits into heading-keyed fragments, renders to HTML; backs the `/docs` viewer and `templates/settings.html`'s per-parameter help text |
| **Connectors** | |
| `src/connectors/base.py` | `BaseConnector` ABC + `DocumentSource`, `DocumentEvent`, `EventType` |
| `src/connectors/local_folder.py` | Stat-based folder watcher; `resolve_allowed_root()` confines it to `CONNECTOR_LOCAL_ROOTS` (empty disables the type) |
| `src/connectors/webhook.py` | Receives push events via HTTP POST |
| `src/connectors/sharepoint_connector.py` | SharePoint connector — Graph API delta queries |
| `src/connectors/onedrive_connector.py` | OneDrive connector — Graph API delta queries |
| `src/connectors/microsoft_auth.py` | `get_valid_access_token` — checks expiry, refreshes via Graph |
| `src/connectors/google_drive_connector.py` | Google Drive connector — Drive API v3 changes feed |
| `src/connectors/google_auth.py` | `get_valid_google_access_token` — checks expiry, refreshes via Google OAuth2 |
| `src/connectors/registry.py` | `ConnectorRegistry` singleton |
| `src/connectors/worker.py` | `SyncWorker` daemon — polls connectors, ingests changes |
| **Utils** | |
| `src/utils/logging_config.py` | `JsonFormatter` + `RequestIdFilter`; `LOG_FORMAT=json`; configurable sinks (`console`/`file`/`syslog`) with bounded rotation, degrading rather than failing when a sink cannot be built; startup buffer that replays records logged before `setup_logging()` |
| `src/utils/request_id.py` | X-Request-ID middleware + per-request access log |
| `src/utils/file_validation.py` | Magic-byte + ZIP content validation for uploaded files; prevents content-type spoofing |
| `src/utils/sanitization.py` | HTML/injection cleaning; `fence_open`/`fence_close`/`defuse_fences` — the GR-1a fences around retrieved text |
| `src/utils/encryption.py` | Canonical Fernet `encrypt()`/`decrypt()` for sensitive text columns at rest |
| `src/utils/export.py` | Conversation export: DOCX (python-docx) and PDF (reportlab, optional) |
| `src/utils/workspace.py` | `get_workspace_id()` — reads `X-Workspace-ID` header (or `workspace_id` query param); single source of truth for workspace scoping per-request. `get_scope()` returns the scope the request was *authorised* for, and refuses when no guard has run |
| `tests/unit/test_safe_fetch.py` | A name resolving to a private address is refused, one private answer among several refuses the whole name, redirects are re-validated at each hop, bodies are capped, and a webhook connector without a secret is invalid; S4 — carrier-grade NAT is refused, and so is NAT64 loopback, which `is_global` alone would accept |
| `tests/unit/test_admin_password_policy.py` | An admin creating a user or resetting a password is held to 12 characters, and a non-string password is refused before anything is written |
| `tests/unit/test_request_and_ooxml_limits.py` | The body cap on a declared length and on a chunked body, the upload exemption, the wiring in `create_app()`, and an Office file refused for its total or a zip-bomb ratio at upload and in all three loaders |
| `tests/unit/test_passwords_service.py` | Written against mutation survivors: an inactive user is refused even with the right password, a user with no hash is refused, the stored hash is PBKDF2-SHA256 with a 16-character salt |
| `tests/unit/test_users_service.py` | Written against mutation survivors: the identity a caller gets (given or default workspace, anonymous, a disconnected database), no hash in what create and list return, keeping an admin an admin is no demotion |
| `tests/unit/test_change_own_password.py` | `POST /api/users/me/password` — the service's decisions, then the route: a wrong current password is 400 (a 401 signed the user out), the new password needs 12 characters, a revoked token is refused, the caller changes only their own account, and guessing is rate-limited like login |
| `tests/unit/test_frontend_change_password.py` | The Account tab under node — the exact request it sends, nothing sent for a mismatch, an empty field or 11 characters, the form cleared on success and kept on a refusal |
| `tests/integration/test_change_own_password.py` | The same change against Postgres — afterwards only the new password signs in, and a refused change leaves the account as it was |
| `tests/unit/test_placeholder_secrets_refused.py` | Every `.env.example` placeholder for `SECRET_KEY`, `JWT_SECRET_KEY` and `ADMIN_PASSWORD` stops the boot in every `APP_ENV`, read from the example itself; `ADMIN_PASSWORD` needs 16 characters; a placeholder key is no longer swapped for a generated one, while an unset key still is |
| `tests/unit/test_oauth_state_and_pkce.py` | The OAuth `state` carries the user who began the flow (the callback cannot read the session: the provider's redirect is cross-site and the cookie is SameSite=strict), expires, is single-use, is not interchangeable between providers, and its PKCE challenge is the S256 of a per-flow verifier |
| `tests/unit/test_general_rate_limit.py` | `RATELIMIT_GENERAL` on the real application: a route without its own limit gets a 429 past it, a decorated route keeps its own, the polled routes have none, and a Redis that is down does not fail requests |
| `tests/unit/test_security_headers.py` | Every response carries a CSP, nosniff, a referrer policy and framing denial; HSTS only over TLS; and CORS never falls back to a wildcard or a scheme-less origin. Asserts the remaining `'unsafe-inline'` too, so removing it is a visible change |
| `tests/unit/test_upload_isolation_and_size.py` | Each upload stages into its own directory so two of the same filename cannot collide or delete each other, `MAX_CONTENT_LENGTH` is enforced while the body streams, and more than one uvicorn worker aborts the boot |
| `tests/unit/test_chat_additional_workspaces_authorised.py` | Chat's `additional_workspace_ids` are authorised like the primary workspace — a member may name their own, an admin any, a workspace API key none — and one foreign id refuses the request before any retrieval |
| `tests/unit/test_multi_hop_keeps_the_request_scope.py` | ADR-6 — a question the planner splits passes the chat's `source_ids` and `additional_workspace_ids` to every sub-question, and its citations name their tier and weak relevance like the single-query path's |
| `tests/unit/test_chat_conversation_is_authorised.py` | A chat naming a conversation outside the authorised scope is a 404 before any retrieval or write, the lookup uses that scope, and the caller's own conversation is still answered |
| `tests/integration/test_rating_ids_are_in_scope.py` | Against Postgres: the caller's own and the global tier's chunks are citable, a foreign, retired or archived one is not, nor a global one where the tier is closed; a message is found only in a live conversation of the scope |
| `tests/unit/test_frontend_feedback_workspace.py` | A rating sends the active workspace, so the server checks its ids there rather than in the default one |
| `tests/integration/test_save_message_scope.py` | Against Postgres: `save_message` writes into the caller's own live conversation, and returns None for another workspace's or a retired one, leaving it as it was |
| `tests/unit/test_tools_read_the_request_scope.py` | The LLM's retrieval tools search the scope of the request they answer, and refuse outside one |
| `src/utils/body_limit.py` | `BodySizeLimitMiddleware` — 413 when a request body passes `MAX_CONTENT_LENGTH`, on the declared length and again as bytes arrive; the upload route is exempt and caps each file instead |
| `src/utils/safe_fetch.py` | `safe_fetch()`/`resolve_and_validate()` — the one way this application retrieves a URL it was handed. Resolves the name and refuses any non-public address it answers with, re-validates every redirect, and caps bytes and time. Used by web search and the webhook connector |
| `src/utils/scope.py` | `Scope`, `ALL_WORKSPACES`, `scope_predicate()` — the workspace a query is restricted to. Removes `None` as a value, so "every workspace" must be said rather than reached by omitting an argument. Also `request_scope()`/`current_request_scope()`, the per-request workspace the LLM retrieval tools read — they are called by the model, so they have no argument to carry one |

| `tests/unit/test_retrieved_context_is_fenced.py` | Every retrieved document and web result reaches the prompt inside a fence naming its source; content, a section title or a filename cannot close the fence or break its attribute, the length budget never cuts one, and the system prompts say what fenced text is |
| `tests/unit/test_memory_reads_user_turns_only.py` | Memory extraction sees only `role == "user"` turns: an assistant turn carrying a planted instruction, a system or tool turn, and a turn with no role all stay out of the transcript |
| `tests/unit/test_injection_flags.py` | Each kind is found by the text it names and stays quiet on the near-misses business documents carry (`System: 2`, "you are now logged in") |
| `tests/unit/test_frontend_injection_flag_badge.py` | The Documents page badges a flagged document, names the kinds, and leaves an unflagged or pre-scan one alone |
| `tests/integration/test_injection_fixtures.py` | GR-1's acceptance — eleven adversarial documents (text, Markdown, Word paragraph and table cell, spreadsheet cells, slide, white-on-white PDF) ingested for real: each flagged with its kind, a control not, the instruction kept inside its fence, nothing reaching memory extraction; PPTX speaker notes asserted not ingested |
| `src/utils/caller.py` | `RequestCaller` and `ROLE_LEVELS` (viewer < editor < owner < admin) — who the request was authorised as, bound for the chat stream like the scope, so the tool executor can check a tool's minimum role and a plugin's `identity` handle can read it |
| `src/utils/text.py` | `STOP_WORDS` and `content_terms()` — a question's topic words, any script, operator-free; what the lexical arm searches for, and the stop-word set active learning shares |
| **Infra / Config** | |
| `requirements.in` | Runtime dependencies, hand-written — the input `requirements.txt` is compiled from |
| `requirements-dev.in` | Test tooling, hand-written; constrained by `requirements.txt`, never installed into the image |
| `requirements.txt` | **Generated** by pip-compile — full transitive closure, deliberately without hashes (see `requirements.in`); what Docker and CI install |
| `requirements-dev.txt` | **Generated** by pip-compile — the test tooling's closure, without hashes; CI only |
| `pyproject.toml` | Tool config — `[tool.ruff]`, `[tool.pytest.ini_options]`, `[tool.coverage.*]`, `[tool.bandit]`, and `[tool.importlinter]`: ADR-7's layer contracts with today's recorded exceptions |
| `.gitattributes` | Forces LF on `scripts/scaleway/` — those files run on, or are handed to, a Linux host, and a Windows checkout with `core.autocrlf=true` otherwise ships them CRLF (a cloud-init once arrived as `#cloud-config` + CR). Exempts `static/vendor/` from any end-of-line conversion, so the vendored builds stay byte-identical to their recorded integrity |
| `docker-compose.yml` | Full stack: app + PostgreSQL + Redis + Ollama |
| `Dockerfile` | Multi-stage build on Docker Hardened Images — `dhi.io/python:3.12-dev` builds the venv, `dhi.io/python:3.12` runs it as uid 65532 with no shell or package manager; source and venv owned by root, only `logs/`, `uploads/` and `data/` writable |
| `docker-entrypoint.py` | Container entrypoint — expands `SERVER_PORT`/`UVICORN_WORKERS`/`UVICORN_TIMEOUT` (the hardened base has no shell to do it) and `exec`s uvicorn so it stays PID 1 |
| `docs/DEPLOYMENT.md` | Docker Compose deployment: secrets, resource limits, upgrade/rollback, TLS, security checklist |
| `docs/grafana-dashboard.json` | Importable Grafana dashboard (uid `localchat-rag-v1`, 19 panels; the Model Usage row is OBS-1a) |
| `tests/conftest.py` | Shared pytest fixtures |
| `tests/utils/` | Shared test helpers (`helpers.py`, `auth.py`, `fake_ollama.py`, `js_harness.py`) used across the suites |
| `tests/unit/test_oauth_routes_identity.py` | The OAuth callbacks store a token against a real user or refuse; no `"admin"` string fallback |
| `tests/unit/test_templates_use_relative_asset_urls.py` | Templates reference their own assets root-relative — Starlette's `url_for` returns an absolute URL carrying the scheme the app thinks it serves, which is `http` behind a TLS-terminating proxy, and the browser then blocks every stylesheet and script as mixed content |
| `tests/unit/test_frontend_docs_links.py` | The Docs viewer resolves a doc's relative `[X](X.md)` links to catalogue slugs — rendered as written they pointed at `/docs/X.md`, which nothing serves, so every cross-document link in the viewer was the JSON 404 |
| `tests/unit/test_upload_staging_is_cleared.py` | An uploaded document must not outlive the ingest that consumed it — a crash between write and ingest leaves a staged file that nothing deletes, so startup sweeps the staging area |
| `tests/unit/test_pool_checks_connections.py` | The pool passes `check`, also when the database had to be created first |
| `tests/integration/test_pool_survives_a_lost_database.py` | Kills the pool's own backends with `pg_terminate_backend` and proves the next caller still gets a working connection; includes the unchecked pool failing, so the fix is measured against the bug |
| `tests/unit/test_db_sslmode.py` | Every database connection carries an explicit `sslmode` — libpq's `prefer` default silently accepts an unencrypted connection, which a managed database over the internet must not |
| `tests/unit/test_health_probes_database.py` | `/api/health` reports the database it can reach now, not the one it reached at boot; a TCP check is not enough, since a pooler accepts the socket regardless |
| `tests/unit/test_active_model_is_chat_capable.py` | An embedding model must never become the active chat model; also that `/api/status` reports `ready: false` when no model can chat, while `/api/health` deliberately stays healthy so no container is restarted for it |
| `tests/unit/test_metrics_auth_admits_admins.py` | `_check_metrics_auth()` admits both of the metrics endpoints' legitimate callers — a scraper's `METRICS_TOKEN` bearer and an admin session cookie, which is what the dashboard has and what setting the token used to 403 |
| `tests/unit/test_ef_search_persistence.py` | A transaction-pooling proxy silently drops `hnsw.ef_search`; the pool now reads it back and warns, and these prove it warns on the observed value, only once, and not at all when it stuck |
| `tests/unit/test_proxy_trust_is_not_wildcarded.py` | Drives uvicorn's `ProxyHeadersMiddleware` to prove a forged `X-Forwarded-For` cannot set the rate-limit key, and keeps the shipped overlay matching that. Includes the wildcard case still being forgeable, so the fix is measured against the bug |
| `tests/unit/test_one_authentication_resolver.py` | All three guards resolve the caller through `resolve_principal`, so revocation is checked everywhere and the role comes from the database rather than the JWT claim; plus the env-var admin as a bootstrap-only credential. Includes an AST check that no guard reads `claims.get("role")` again |
| `tests/unit/test_jwt_library_is_pyjwt.py` | A `python-jose`-signed token still verifies after the swap to PyJWT (the fixture cannot be re-made once jose is uninstalled), and neither lock pins `python-jose` or `ecdsa` again |
| `tests/unit/test_local_folder_least_privilege.py` | The `local_folder` connector reaches only inside `CONNECTOR_LOCAL_ROOTS`, and only a global admin may create or repoint one. Covers `/etc`, `..`, a symlink out of an allowed root, and a sibling sharing a path prefix (`commonpath`, not `startswith`) |
| `tests/unit/test_object_authorization_matrix.py` | Every route addressing an object by id is scoped to a workspace. Walks the AST of `src/` and fails on any call to a workspace-scoped database method that omits `scope=`, so a *new* route cannot repeat C1/C2 |
| `tests/unit/test_purge_requires_retired.py` | `require_retired` locks the row and refuses a live or missing one, `purge_refusals` makes that a 409 or a 404, and all five purge routes send it |
| `tests/integration/test_purge_requires_retired.py` | R-9 against Postgres, for the document, conversation, connector, workspace and user purges: a live row is refused and survives, a missing one is not found, a retired one is destroyed |
| `tests/unit/test_purge_preconditions.py` | The Clark-Wilson purge TPs — a cited conversation or a user with memberships is refused before any DELETE |
| `tests/unit/test_token_accounting.py` | A streamed chat against `fake_ollama` adds exactly the tokens its `done` object reported, non-streamed and tool calls count too, and no counter carries more than the model and path labels |
| `tests/unit/test_degradation_paths.py` | The exception paths that change behaviour: the four narrowed handlers absorb a malformed timestamp and let anything else escape, and the settings page still renders when its stats do not |
| `tests/unit/test_settings_page_stats_are_admin_only.py` | `/settings` renders for anyone, but gathers admin stats and renders the Observability and RAG Parameters tabs only when the database says the caller is an admin: not for an anonymous caller, a user, or a token that claims admin. Renders the real template too, which the stubbed tests missed when the page 500ed for every non-admin, and an admin page whose stats could not be gathered |
| `tests/utils/js_harness.py` | `run_js()` — executes a real `static/js` file under node with stubbed browser globals; runs ES modules that import their siblings (`chat.js`) as well as standalone scripts; `fields=` sets input values before the module runs, as a user typing would; `run_js_snippet()` runs a few lines of module code beside the sources and returns `globalThis.result`, for a pure function a module exports; how frontend branch logic is tested |
| `tests/utils/auth.py` | `auth_headers()`, `authorise_db()`, `authenticated_state()` — how a test authenticates for real |
| `tests/utils/fake_ollama.py` | TQ-2 stub for Ollama — bag-of-words embeddings (deterministic, and meaningful so ranking assertions are real) plus a canned chat stream whose final object reports one token per word |
| `tests/e2e/conftest.py` | Starts a real LocalChat (uvicorn subprocess + CI's Postgres + the fake Ollama) and points Playwright's `base_url` at it; `server_env` lets a suite override the server's environment (this suite raises the login and upload limits, since every request comes from 127.0.0.1); `sign_in()` goes through the login form |
| `tests/perf/conftest.py` | Reuses `live_server`, raising `RATELIMIT_CHAT` — at its 10/min default a concurrency run measures slowapi, not the event loop |
| `tests/perf/test_concurrency_canary.py` | `/api/health` stays answerable while concurrent SSE streams run; prints the canary spread every run |
| `tests/e2e/test_golden_path.py` | Sign in, upload, ask, and the answer cites the uploaded file |
| `tests/e2e/test_access_paths.py` | The eight paths around the golden one, in Chromium: sign-out closes the app, also before any script has loaded, a cookie replayed after sign-out is refused, the workspace switcher changes the documents shown (and survives a reload), an admin creates a user who lands in the granted workspace only, a viewer sees no upload control and the server refuses one anyway, an API key created in Settings reads its own workspace and gets 403 for another, and a user opens Settings with only their own tabs and no failed request |
| `scripts/scaleway/bootstrap_billing_alert.sh` | Scaleway budget + alert + webhook (§8 of `DEPLOYMENT_SCALEWAY.md`) — the cost guardrail Terraform cannot express; one `budget list` reads the whole tree, so every level is matched before it is created and a re-run writes nothing |
| `tests/unit/test_lock_is_cpu_only.py` | The runtime lock installs torch from the PyTorch CPU index (`+cpu`), pins no `nvidia-*`, `cuda-*` or `triton`, and names the index. The resolver picks CPU torch by version ordering, not a pin, so a lagging index would silently bring CUDA back |
| `tests/unit/test_bootstrap_billing_alert.py` | The cost guardrail's decision logic — runs the script against a recording `scw` shim and asserts the exact call sequence; covers the refuse-rather-than-duplicate paths the live CLI cannot be tested for |
| `scripts/scaleway/provision.sh` | Phase 1 on Scaleway in one idempotent run — scoped project, Serverless SQL Database with both CPU bounds, IAM application + project-scoped policy, and the API key whose secret is written to a 600-mode file outside the repo. Every tunable is `PROVISION_`-prefixed because the app's own `.env` defines `APP_NAME` |
| `tests/unit/test_provision_scaleway.py` | The provisioning decisions — a second run creates nothing, the policy is project-scoped, the secret never reaches stdout, and an unreadable reply provisions nothing |
| `scripts/scaleway/landing/index.html` | The public landing page served at `atospoc.solbyco.nl` — the deployment's summary, by hand. Version-controlled because the LocalChat stack is ephemeral and this host is not; carries no ids, addresses or keys, since it is served publicly (§13 of `DEPLOYMENT_SCALEWAY.md`) |
| `scripts/scaleway/landing/build.py` | Generates the other two pages: `log.html` from `DEPLOYMENT_LOG.md` with every identifier, address and endpoint replaced by a placeholder (and refuses to write if one survives), and `deploy.html` from the seven scripts, each linked to its current version on GitHub. Takes its stylesheet from `index.html` |
| `scripts/scaleway/landing/log.html`, `deploy.html` | **Generated** by `build.py`; committed because the host serves files, not a build |
| `tests/unit/test_landing_pages.py` | The IVP for §13 — the committed pages match their sources, the redaction catches every kind of identifier the log holds, and `log.html` carries nothing identifier-shaped |
| `scripts/scaleway/deploy_container.sh` | Phase 2 — the Serverless Container namespace and container, idempotent. Encodes what a manual deploy taught: `memory-limit-bytes` needs a G/GB unit, an update replaces the whole environment map so every variable is re-sent, and secrets go in `secret-environment-variables` where Scaleway never echoes them back |
| `scripts/scaleway/deploy_embeddings.sh` | Phase 4 — private network, a security group that drops inbound, and a `DEV1-M` in `fr-par-2` running Ollama; wires the container to the instance's private IPv4. Pulls no model: that goes through the app (see below) |
| `scripts/scaleway/ollama-cloud-init.yaml` | Installs Ollama and binds it to 0.0.0.0 so the private network can reach it. Deliberately pulls no model — the cloud-init pull failed silently once and left a box with no way in to diagnose it |
| `scripts/scaleway/verify_deployment.py` | Phase 3 as a gate — health, admin login, the version (on `/api/settings/stats`, not `/api/status`), ingest, and a *semantic* retrieval whose query shares no words with what it matches; `--pull-model` pulls an embedding model through the app |
| `tests/unit/test_deploy_scripts.py` | The deployment decisions — the memory unit, pinned scale, secrets kept out of the plain map, a second run updating rather than duplicating, and the Ollama box landing in `fr-par-2` behind an inbound-drop security group |
| `scripts/scaleway/verify_database.py` | Gates a deployment against a live Serverless SQL Database: TLS is required (routing is by SNI), pgvector installs, `hnsw.ef_search` survives a transaction boundary, and the identity can do DDL but cannot drop the database |
| `scripts/scaleway/panic_teardown.sh` | The cost kill switch — deletes everything billable in ONE project, most expensive first, taking volumes and IPs with the server; dry run unless `CONFIRM=DESTROY`, and the organisation's default project is refused outright |
| `tests/unit/test_panic_teardown.py` | The kill switch's decisions — asserts the delete flags that stop the burn (`with-volumes`, `with-ip`), the order, that a failure never stops the sweep, that the default project is refused, and that the Private Network is retried a bounded number of times because deletes release their network attachments asynchronously |
| `scripts/session-status.sh` | `git session-status` alias target — flags orphaned branches, sync drift, open PRs |
| `scripts/eval_retrieval.py` | Scores retrieval against fixed question/source pairs; `--compare graph\|reranker` runs both arms, and refuses when the feature under test never fires. `--corpus` takes any directory and ingests every type the app supports, so a maintainer's own .pptx/.docx/.xlsx set can be scored, not just Markdown |
| `scripts/eval_answers.py` | Answer-level evaluation on a private corpus: `draft` proposes question/reference/verbatim-proof cases (skipping tables of contents and templates), `run` retrieves and answers through the chat's own path and has a judge grade correctness and faithfulness (`--judge-prompt v1\|v2\|v3`; v3, the default, grades correctness against the reference alone), `rejudge` re-grades existing answers under edited cases, `calibrate` makes a blind grading sheet showing each reference's source, measures judge agreement, names who graded, and leaves out a reference the grader flagged until it is corrected, `check` enforces the committed baseline and refuses a run measured with a different model or judge. Refuses to write its corpus-quoting outputs inside the repository |
| `scripts/eval_review.html` | Offline, single-file viewer: review drafted cases one at a time with the proof highlighted in its passage (accept/reject/edit), or grade calibration answers blind (yes/partial/no) beside the reference's source, flagging a wrong reference. Every change saves to the JSON file in Edge/Chrome, and says so when it did not; nothing leaves the machine |
| `tests/eval/answer_baseline.json` | The committed baseline: aggregate metrics, models, tolerance and judge calibration only; the cases and answers quote a private corpus and stay outside the repository |
| `tests/unit/test_eval_answers.py` | What turns model output into a score: verbatim proof matching, JSON extraction from a model reply, ranks by document not chunk, metrics combined across cases, the regression tolerance, judge agreement, and the privacy guard |
| `tests/eval/retrieval_cases.yaml` | The 20 pairs, each with a `proof` string checked against the corpus before scoring |

| `tests/eval/baseline.json` | The retrieval gate's baseline: recall@1/recall@5/MRR on the 20 pairs with the bag-of-words stub, and the retrieval settings it was taken under. Changed only by `--write-baseline`, in the PR that moves retrieval |

| `tests/unit/test_eval_retrieval_gate.py` | Rank is relevance, not position; the exact comparison fails on a fall, a rise, changed settings or a different case count; and the gate refuses when the reranker it promises did not load |
| `tests/unit/test_eval_retrieval_corpus.py` | The eval harness reaches a corpus that is not `docs/` — every supported type is ingested, skipped files are named, and a case's source resolves outside the repo |
| `scripts/bench_concurrency.py` | Concurrent SSE load against `/api/chat`; p50/p95 TTFT plus an `/api/health` canary that exposes a blocked event loop; `--max-canary-ms` fails a run by hand with the same verdict `tests/perf/test_concurrency_canary.py` applies in CI |
| `tests/unit/test_bench_concurrency.py` | The canary gate's verdict: fails on the worst probe, and treats an empty sample as a failure rather than a pass; and `--max-canary-ms` actually fails the script |
| `tests/unit/test_permissions_doc_matches_routes.py` | The IVP for `docs/PERMISSIONS.md` — every route has a row, no row is stale, and the distribution total matches the table |

| `tests/unit/test_lexical_query_terms.py` | The lexical arm ORs a question's content words into `to_tsquery`; also that no tsquery operator survives into the expression |
| `tests/unit/test_env_example_is_read.py` | The other direction: every variable `.env.example` names, and every row of CONFIGURATION.md's reference tables, is read by `config.py`, `app.py`, the entrypoint or a compose file and an uncommented example value matches the code's default unless listed as a deliberate placeholder |
| `tests/unit/test_configuration_doc_covers_config.py` | The IVP for `docs/CONFIGURATION.md` — every env var `config.py` reads is documented, and nothing outside `config.py` calls `os.getenv` |
| `tests/unit/test_docs_reference_what_exists.py` | Every repository path and `/api/...` endpoint a current-state document names exists. The journal is excluded: `docs/history/` by location, CHANGELOG by name; each deliberate exception carries a reason |
| `tests/unit/test_strict_typing_covers_layers.py` | Every module in `src/services/` and every repository in `src/db/` is in `pyproject.toml`'s strict mypy list |
| `tests/unit/test_app_version_is_consistent.py` | `APP_VERSION` is declared in `config.py`, `docker-compose.yml` and `CONFIGURATION.md` with nothing deriving it from the tag; this fails when they disagree |
| `.github/dependabot.yml` | Weekly pip + Actions updates; auto-assigned, labels `dependencies`/`ci` |
| `.github/ISSUE_TEMPLATE/improvement.md` | Structured improvement-feedback issue form |
| `tests/unit/test_compose_hardened_services_use_exec_form.py` | Every compose service built from the hardened `Dockerfile` uses exec-form `command`/`healthcheck` and names no absent binary (`sh`, `curl`) — the check `docker-smoke` does not cover, since it boots `app` only |
| `tests/unit/test_published_image_is_signed.py` | The publish workflow signs, attests the SBOM and attests provenance for the pushed digest, only when it pushes, with the permissions that needs and every action pinned to a commit; and a release tag that disagrees with `APP_VERSION` stops the job, run through the step's own script. The workflow runs only after merge, so a dropped step would otherwise fail nowhere |
| `tests/unit/test_ci_overlay_is_narrow.py` | Pins `docker-compose.ci.yml` to exactly the two things a runner cannot provide — an equality check, so a key nobody anticipated fails it too. The job's value is that it attacks the config *as shipped*; every key the overlay grows is a key the job silently stops testing |
| `tests/unit/test_compose_passes_production_required_vars.py` | The runtime image pins `APP_ENV=production`, so every service built from `Dockerfile` must be handed every variable `config.py` refuses to import without. Derives the required set from `config.py`'s own `raise` statements, so a new one fails here rather than in a container |
| `tests/unit/test_security_contract.py` | The auth layer's observable contract, written against named surviving mutants |
| `tests/unit/test_workspace_access_contract.py` | The workspace authorisation path, same method |
| `scripts/mutation_gate.py` | Runs `mutmut<3` over the isolation-critical modules and the services, screens the result for a broken harness, fails under the agreed kill rate |
| `.github/workflows/mutation.yml` | Nightly mutation gate (`workflow_dispatch` takes a threshold); not in the ruleset |
| `.github/workflows/codeql.yml` | CodeQL `security-extended` on push/PR to main + weekly scan |
| `.github/workflows/tests.yml` | CI: `restore-proof` (OPS-4 — dumps and restores the real schema, asserts a similarity query on the far side, and pins both the superuser and non-superuser recipes in `OPERATIONS.md`); `unit-tests` (ruff + mypy + bandit + `lint-imports` + pip-audit + pytest unit) + `core-without-plugins` (PC-4 — deletes everything in `plugins/` but its README, then ruff and the fast suite) + `integration-tests` (postgres:pg16 service + pytest integration, excludes ollama) + `docker-smoke` (builds the hardened image, asserts uid 65532 / no shell / native imports / catalogued docs present, boots it against postgres on a non-default port) + `repo-hygiene` (tracked-artifact/gitignore check, Flask-import ban, inline `on*=` handler ban and inline `<script>` cap — both enforce the CSP, Conventional Commits warning) + `perf-canary` (PERF-2 — `/api/health` probe under concurrent SSE, 1000 ms ceiling; **required**) + `e2e` (the golden path and the access paths in Chromium) + `retrieval-gate` (EV-1 — scores retrieval against `tests/eval/baseline.json`, exactly) + `security-smoke` (P2-2 — boots `docker-compose.yml` *with* the nginx overlay, then attacks it over the wire: a forged `X-Forwarded-For` wins no fresh rate-limit budget; **required**). Ten jobs; nine are in the ruleset (all but `restore-proof`). |
| `.github/keys/pgdg-ACCC4CF8.asc` | The PostgreSQL apt repository's signing key, which `restore-proof` installs `postgresql-client-16` with; kept here so an outage at www.postgresql.org cannot fail the job, and checked against PGDG's fingerprint before use |
| `.github/workflows/sonarcloud.yml` | SonarCloud scan on push/PR to main. Runs the unit and integration suites against Postgres and Redis, combines their coverage into the XML SonarCloud reads, and fails under 85.8% of `src/` |
| `.github/workflows/gitleaks.yml` | Secret-scanning on push/PR to main |
| `.github/workflows/docker-publish.yml` | Builds and publishes the app's Docker image; signs every pushed digest with cosign (keyless) and attests an SPDX SBOM and build provenance to the registry; a `v*` tag must match `APP_VERSION`, since tags are set by hand. Verification is in `DEPLOYMENT.md` |
| `docs/INTEGRATION_TESTS.md` | How to run integration tests locally and CI setup instructions |
| `docs/history/RAG_QUALITY_2026-11.md` | What limits answer quality, measured 2026-11-20: retrieval (the proof reaches the model in half the questions), then model size (blind grades 0.80 for a 3B model, 0.95 for 14B), then the prompt; and why the mistral judge's `answer_correct` cannot measure it |
| `docs/history/TEST_QUALITY_AUDIT.md` | Mutation-testing (mutmut) methodology + per-module test-quality findings; environment setup notes (Docker, isolated worktree, mutmut 2.x vs 3.x) |
| `docker-compose.nginx.yml` | Nginx TLS overlay — compose with `docker-compose.yml` to add HTTPS termination. Pins the `frontend` network to a fixed subnet and trusts only that as a proxy; puts `nginx` on it, without which `proxy_pass` could not resolve `app` |
| `docker-compose.ci.yml` | CI-only overlay for `security-smoke` — resets the NVIDIA device reservations on `app`/`ollama` (Compose enforces them at container *start*, so a GPU-less runner dies with `could not select device driver` while `docker compose config` looks fine) and stubs the 9.7 GB Ollama image. Nothing else; `tests/unit/test_ci_overlay_is_narrow.py` is what keeps it that way |
| `nginx/nginx.conf` | Nginx config template — replace `YOUR_DOMAIN` and mount certs before use. Sets `X-Forwarded-For` to `$remote_addr` (replacing, not appending) so a caller cannot choose its own rate-limit key |
| **Design** | |
| `design/README.md` | What the two design canvases are, what is tracked vs generated, and the state of the redesign |
| `design/localchat-ui/*.dc.html` | Three minimal directions for the chat screen plus a reproduction of today's UI — the decision record |
| `design/quiet-utility/*.dc.html` | Direction A built out: Chat, Documents, Models, Settings, and `System.dc.html` (tokens + what it removes from `style.css`) |
| **Frontend** | |
| `static/js/ui.js` | Pure rendering helpers (no state): `escapeHtml`, `formatMessageText`, `buildSourcesPanel`, `groupSources` (one citation per document and tier; tags a global contribution), etc. |
| `static/js/conversation.js` | Conversation state + sidebar + message DOM mutations; exports `getChatHistory`, `loadConversation`, `addUserMessage`/`addAssistantMessage` and the rename/delete helpers — `sendMessage` lives in `streaming.js` |
| `static/js/streaming.js` | SSE event loop and `sendMessage()`; owns `isStreaming` flag |
| `static/js/chat.js` | Slim orchestrator (~90 lines) — wires event listeners to the three modules above |
| `static/js/ingestion.js` | Document upload progress (SSE) on `templates/documents.html`; GKB-2's contribute (select, review, confirm) and withdraw controls and the "shared globally" tag |
| `static/js/settings.js` | Theme picker + appearance settings on `templates/settings.html` |
| `static/js/workspace.js` | Workspace switcher dropdown + create-workspace modal, wired into `templates/base.html` |
| `static/js/account.js` | Account tab in Settings — every signed-in user; change your own password. Catches an empty field, a short or mismatched new password before sending, and shows the server's reason when it refuses |
| `static/js/logs.js` | Logs tab in Settings — admin-only; level/search filter over `/api/logs`, escapes every field before it reaches the DOM |
| `static/js/users.js` | Users tab in Settings — admin-only; user cards with workspace access, create/grant modals, role change, retire, purge; Integrations section for workspace API keys (create, list, revoke) |
| `static/js/confirm.js` | `window.localchatConfirm()` — the in-app confirmation modal every destructive action uses; native `confirm()` is banned in `repo-hygiene` |
| `static/js/auth.js` | Session handling — wraps `fetch` to redirect to `/login` on 401, drives the login form |
| `templates/login.html` | Login page — the one template that renders without a session |
| `templates/chat.html` | Chat page — transcript, composer, and the RAG, Web and knowledge-tier toggles; driven by `chat.js` |
| `templates/models.html` | Model management page; driven by `models.js` |
| `static/js/statusbar.js` | Status bar poll (active model, document count) — extracted from `base.html` so the CSP can refuse inline scripts |
| `static/js/models.js` | Model management page — extracted from `models.html`, same reason |
| `static/js/settings-page.js` | Settings page: stats, memory actions, RAG parameter sliders — extracted from `settings.html`, same reason |
| `static/js/docs.js` | Documentation viewer (`templates/docs.html`) — fetches `/api/repo-docs`, renders nav + selected doc HTML |
| `static/js/bootstrap.bundle.min.js` | Vendored Bootstrap 5 JS bundle |
| `static/vendor/` | chart.js 4.5.1 and mermaid 11.17.2, unmodified npm `dist` builds with their MIT licences; `README.md` records each tarball's integrity and how to upgrade. Served from this origin so `script-src` names no CDN |
| `templates/docs.html` | Documentation viewer shell — nav list + content pane, populated client-side by `docs.js` |
