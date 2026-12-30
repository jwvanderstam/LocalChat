# Changelog

Notable changes to LocalChat. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This file starts at v3.0.0-beta.1. Earlier work is in the commit history and, with the
reasoning attached, in [docs/history/LESSONS_LEARNED.md](docs/history/LESSONS_LEARNED.md).

## [Unreleased]

## [4.0.0] — 2026-12-30

A major release: an upgrade asks you to act. Search finds far more answers, most of all in
Dutch; other AI assistants can search a workspace over MCP; and an outside security audit, with
a separate review, led to a long list of fixes. A lot is gone: the cloud connectors, the old MCP
servers, two caches, three tables and a second PDF reader.

### Upgrading from 3.9.0

Do these in order. The entries below say why.

1. **Make a backup** ([how](docs/OPERATIONS.md)). The upgrade embeds every document again and
   deletes three tables.
2. If you ran the `mcp` compose profile, remove its containers **before you pull**:
   `docker compose --profile mcp rm -sf mcp-local-docs mcp-web-search mcp-cloud-connectors`
3. With an NVIDIA card, add `COMPOSE_PATH_SEPARATOR=,` and
   `COMPOSE_FILE=docker-compose.yml,docker-compose.gpu.yml` to `.env`, or the models run on the CPU.
4. In `.env`, remove `OLLAMA_EMBEDDING_MODEL` if it names `nomic-embed-text`, and remove
   `REDIS_ENABLED=False` unless you want Redis off.
5. Pull the new version, start it, then run
   `docker compose exec ollama ollama pull qwen3-embedding:0.6b`. Chat and upload refuse until
   the model is there.
6. If you used the Google Drive, OneDrive or SharePoint connector, delete it and withdraw
   LocalChat's access in your Google or Microsoft account.

If you call the API, or run a bot: more than 60 requests a minute to one path now gets a 429,
refused requests carry `message` instead of `error`, a refused chat field answers 400 instead of
422, and a question that cannot be searched answers 503. A reverse proxy in front of a
plain-HTTP installation must pass the `Host` header through.

### Security

- **A browser's write from another origin is refused** with a 403. Scripts and other clients
  that send no `Origin` header are unaffected. A reverse proxy in front of a plain-HTTP
  installation must pass the `Host` header through.
- **A connector is removed when its creator becomes a viewer,** as it already is when they
  leave the workspace. Imported documents stay.
- **A password change also ends a session opened in the same second.**
- **Tighter checks** on outbound fetches, Office uploads, links inside watched folders and the
  page you return to after signing in. Links that leave a watched folder are now skipped, also
  those into another allowed root; documents imported through one earlier stay in the workspace.
- **PDF files are read with `pypdf` alone.** `pdfplumber` could use gigabytes of memory on a
  small crafted file. Table rows still reach the text on one line each, but no longer with `|`
  between the columns, and words sometimes run together. Documents imported earlier are unchanged.
- **Limits on size and time.** A document of more than 10,000 chunks is refused, as is an upload
  request of more than ten times `MAX_CONTENT_LENGTH`. A webhook connector holds at most 1,000
  waiting events and answers 503 past that; the `metadata` field of a delivery is now ignored.
  A fetch that has not delivered its body within a minute is given up, and one webhook's sync
  takes no new event after a minute. An Office file may unpack to 50 MB (was 200 MB). Reading a
  PDF stops after two minutes. A Python file over 2 MB is split as plain text.
- **Documents are read one at a time,** images apart, so that several uploads at once cannot
  exceed the container's memory. An upload or a connector sync waits for the one before it.
- **A manual connector sync** is run by the background worker within a few seconds, so two syncs
  never run at once.
- **A connector made before its creator was recorded is removed,** like one whose creator left.
  Make it again if you still want it. Imported documents stay.
- **Ollama's cloud models are switched off in the Docker setup** (`OLLAMA_NO_CLOUD`). With an
  Ollama account signed in, a model tagged `cloud` sent the question and its passages to
  Ollama's servers. If you use one, remove that line from `docker-compose.yml`.
- **A failed migration stops the start.** The error was logged and the app served whatever
  schema was there. Row-level security is created and forced by migrations, so a failed
  upgrade could leave workspaces without it while everything looked healthy. A database
  newer than the code still starts, with a warning: that is the supported rollback.
- **transformers 5.27.1** (was 5.16.1), for CVE-2026-145808, rated high: `transformers serve`
  could be made to load an arbitrary model. LocalChat loads its reranker in-process and never
  runs that server. The bump brings huggingface-hub 2.8 with it.
- **Pillow CVE-2026-137940 is suppressed in the dependency scan.** No fixed release exists,
  and nothing here calls the affected `ImageMath`; see SECURITY.md item 14.
- **Changing your password shows the API keys you created that still work,** each with a
  button to revoke it. Keys are not revoked automatically, because integrations such as n8n
  depend on them. A key someone made from a stolen session no longer goes unnoticed.
- **The workspace presence stream is removed** (`GET /api/workspaces/{id}/presence`), and
  `PRESENCE_TTL_SECONDS` with it. No page used it, and an open stream kept sending member ids
  after a sign-out or a password change.
- **Migrations connect with `PG_SSLMODE`.** They opened a connection of their own without it,
  so an installation set to `require` ran its schema upgrade over whatever the server offered.
- **A connector stops when its creator loses access.** Decided with CONN-1 and never enforced:
  a connector kept syncing after that user left the workspace or was retired. Each sync now checks
  first. A connector whose creator is retired or no longer a member is deleted, with its sync log.
  Deactivating an account only pauses its
  connectors until it is active again. The application log records a removal, and the documents
  stay. A global admin needs no membership. To resume, an owner creates the connector again: it
  takes over each of those documents when it next syncs the file, instead of importing it twice.

### Added

- **A stronger judge for the answer evaluation, only when you ask for it.**
  `eval_answers.py rejudge --judge-url` lets a model on an OpenAI-compatible service grade
  whether answers are correct. It shows what it would send and sends nothing until you type the
  key. The documents and the retrieved passages stay on the machine.
- **[Measure and improve answers](docs/ANSWER_QUALITY.md),** a guide to the evaluation.
- **Other AI assistants can search a workspace, over MCP.** `POST /mcp` offers one read-only
  tool, `search_documents`, to any Model Context Protocol client that holds a workspace API
  key. It runs inside the application, on the existing retrieval and permissions: no extra
  container, setting or credential. It is unrelated to the servers removed below, which
  LocalChat used to call itself. How to connect, and when passages leave the machine:
  [docs/MCP.md](docs/MCP.md).
- **Chat answers show their formatting.** Headings, lists, tables and code are rendered instead
  of shown as Markdown signs, and your question stands in its own box.

### Changed

- **Search finds far more answers, most of all in Dutch.** Meaning search and keyword search are
  now ranked together by position. Their scores used to be added up, and hits on common words then
  took nearly every place before the reranker. On 120 questions about public Dutch documents the
  passage with the answer reached the model 68 times instead of 32; on 144 English questions, 108
  instead of 95. A question that is split into parts now gives each part its share of the context.
  **Upgrading:** the setting `SEMANTIC_WEIGHT` is gone and can be removed from an
  `.env`; `POST /api/settings/rag` refuses it. A chat answer no longer carries
  `answer_confidence`, nor its sources `combined_score`; no page used them.
- **One setting runs the Docker stack without Redis:** [how](docs/CONFIGURATION.md#redis). Redis
  stays on by default and keeps the counters of the rate limits. `.env.example` no longer carries
  `REDIS_ENABLED=False`, which started the container and left it unused. **Upgrading:** that line
  still means off in an existing `.env`; delete it to let the app use Redis.
- **A Redis password may hold `/`, `?`, `#` and `%`.** They broke the address.
- **Search understands Dutch much better: the embedding model is now Qwen3** (`qwen3-embedding:0.6b`,
  was `nomic-embed-text`). On 120 questions about public Dutch documents the passage with the
  answer reached the model 32 times instead of 9; on 144 English questions, 95 instead of 88. Both this and the ranking change above were measured on test versions;
  the released code was not run on the full question set.
  Every stored vector now names the model that made it, and search compares only vectors of the
  same model. The limit for using a long-term memory moved with the model, from 0.55 to 0.30.
  After a change of model, stored documents and memories are embedded again in the
  background, with the progress in the status bar. LocalChat no longer uses another installed
  model when the configured one is missing. **Upgrading:**
  make a backup, run `docker compose exec ollama ollama pull qwen3-embedding:0.6b`, and remove
  `OLLAMA_EMBEDDING_MODEL` from an `.env` that still names the old model. See
  [DEPLOYMENT](docs/DEPLOYMENT.md#upgrading-to-the-qwen3-embedding-model).
- **Refusals and failures are answered in one place.** Every route returned its own refusals, and
  most caught every exception to answer a 500. Now a refusal is raised and one handler answers
  it, so a route cannot go on after one. The reason is always in `message`; conversations,
  ratings and `/api/metrics.json` had it in `error`, which is gone. A failure now always reads
  "Internal server error"; some routes said "Failed to ...". An uncaught one also carries the
  security headers, which it did not before. A chunked body over the limit is answered with a
  413; it used to be a 500.
- **Chat names the field it refuses.** The answer is a 400 with the field in `message`, as on every
  route; it was a 422 that said "Invalid request". **Upgrading:** an API client that tests for the
  422, or reads `error` or `details` from a refused chat request, needs changing: `BadRequest`,
  `NoModelConfigured` and `ValidationError` are gone, and so is `DocNotFoundError` from
  `/api/repo-docs`. The body must be plain UTF-8, without a byte order mark. Errors inside the
  answer's stream are unchanged, and so is the workflow in the n8n guide.
- **The layer check covers retrieval, tools, plugins, memory and connectors** as well as routes,
  services and the database (ADR-7). It found retrieval and the tools importing the plugin
  package, and metrics importing the sign-in code. The hook bus is now `src/hooks.py`, the
  plugin loader `src/plugins/loader.py`, and the metrics guard sits with the other route guards.
- **Alembic owns the whole schema.** The base tables were created by 300 lines of SQL in
  `src/db/connection.py` that ran at every start, and altered by migrations afterwards. They
  are migration `0001` now, and `alembic upgrade head` works on an empty database. Existing
  installations do nothing: the resulting schema is identical. Two starts behave differently.
  An installation whose every workspace was purged no longer gets a new `Default` one; an
  admin creates one. And a database user that may not grant `localchat_scoped` now stops the
  start, as a failed migration does, where the app used to start without its database.
- **Faster start.** Documentation pages are rendered when someone opens them. All 33 were
  rendered at every start, about three seconds.
- **cryptography 51.0.1 (#585),** a major. LocalChat uses only its Fernet encryption; 500 tokens encrypted under 50.0.2 all decrypted under 51.0.1.
  Version 51.0.0 refused some existing Fernet keys and tokens, which 51.0.1 fixes.
- **Dependencies: minor and patch updates (#583, #586, #588),** FastAPI 0.167, uvicorn 0.56,
  psycopg 3.3.10, psycopg-pool 3.3.4, SQLAlchemy 2.1.10, pypdf 7.3.1, reportlab 5.1.3 and
  filelock 4.3.0. FastAPI and uvicorn are `0.x` minors, which the drift report counts as
  breaking; the full CI set passed. A later group of twelve (#625) followed.
- **CI actions (#587):** the three `codeql-action` steps together to 4.39.6.
- **Current documents describe only today.** The roadmap lists open, parked and accepted items
  in about 130 lines instead of 2,340; the v3 plan is kept whole in
  `docs/history/ROADMAP_V3.md`. `SECURITY.md` lists only risks that still apply, and resolved
  ones and past findings are in `docs/history/SECURITY_REGISTER.md`. Two residual risks that
  were only noted beside resolved findings are now items 13 and 15. The decision records say
  what holds now, in 240 lines instead of 630, and the Scaleway guide is steps instead of a
  diary, in 270 lines instead of 1,060; both link their earlier full text.

### Removed

- **`PDF_LOADER` and the extractor it was meant to choose.** The setting never did anything: every
  uploaded PDF went through `pdfplumber`, page by page. `pymupdf` and
  `onnxruntime` leave the image with it, and five packages they brought. Remove the line from
  your `.env`; one left behind is ignored.
- **The two caches that kept nothing.** An embedding cache and a query cache were created at the
  start and never read or written. Gone with them are their cards on the Settings page and `cache`
  in the replies of `/api/status`, `/api/health` and `/api/settings/stats`.
- **The Google Drive, OneDrive and SharePoint connectors,** with the `/api/oauth/*` and
  `/api/connectors/available` routes and the `GOOGLE_*` and `MICROSOFT_*` settings. Google Drive
  imported files from outside the folder you chose. OneDrive asked for the whole drive from its
  second sync, SharePoint always read the whole library, both missed files deleted in a business
  account, and a failed sync showed as successful. None was ever tested against a real account.
  Local folders and webhooks stay. **Upgrading:** if you used one, delete the connector through
  `DELETE /api/connectors/{id}` and withdraw LocalChat's access in your Google or Microsoft
  account. The upgrade deletes the stored tokens. Imported documents stay; look through them for
  files you did not mean to share.
- **The tables `oauth_tokens`, `entities` and `entity_relations`,** which nothing used any more.
  Migration `0026` deletes them with their rows. **Upgrading:** make a backup first if you want
  to keep those.
- **The MCP servers.** Compose handed two of the three the database owner's password, a
  superuser, and all three the application's signing keys. None of them worked there:
  `local-docs` and `cloud-connectors` never opened a database connection, and `web-search`
  could not load the configuration without a password it was not given. Chat fell back to
  searching in-process every time, so nothing it does changes. Gone with them are
  `src/mcp_client.py`, the `mcp` compose profile, every `MCP_*` setting, and `mcp` and
  `mcp_servers` in the `/api/status` reply. **Upgrading:** if you ran that
  profile, remove its containers before you pull, or they keep running with those credentials:
  `docker compose --profile mcp rm -sf mcp-local-docs mcp-web-search mcp-cloud-connectors`.

### Fixed

- **PDF and Office files sent through a webhook arrive intact.** They were decoded as text on the
  way and came in damaged. A `fetch_url` that answers with an error is now skipped instead of
  stored as the document. Text files must be UTF-8, as for uploads.
- **The quick start runs on a machine with fewer than 12 processors.** Compose refused to start
  Ollama and the app, because their CPU limits asked for more. The CPU limits and the four
  `*_CPU_LIMIT` settings are removed; the memory limits stay.
- **A model pulled after the app started shows up at once** under Models, not up to a minute later.
- **The README no longer needs Python on your machine** to make the encryption key.
- **Upgrading with an NVIDIA card: the card is now opt-in.** Put `COMPOSE_PATH_SEPARATOR=,` and
  `COMPOSE_FILE=docker-compose.yml,docker-compose.gpu.yml` in `.env` before you update, or the
  models run on the CPU without an error. The stack no longer fails to start without a card.
- **The quick start pulls `llama3.2`,** 2 GB and usable without a GPU. `qwen2.5:14b` is the choice
  for a 12 GB GPU; on a CPU it runs out of Ollama's memory limit.
- **A question over two workspaces found only one of two documents with the same name.** Passages
  were matched on file name and position, so one workspace's passage replaced the other's. They
  are matched on their own id now, and neighbouring passages are dropped only within one document.
- **`eval_answers.py run` works again.** Every question failed on an option that retrieval no
  longer takes, and the test that should have caught it accepted any failure.
- **A malformed request body is refused, not a server error.** Broken JSON answered 500 on 25
  routes, login included, and a list or a value of the wrong type did on 14. Each now gets a 400
  whose `message` names the field. For an API client, refusals from the feedback and conversation
  routes carry `success` and `message` instead of `error`; `limit` and `sync_interval` must be at
  least 1, and a member's `user_id` a UUID; a workspace cannot be renamed to nothing; and an
  update ignores a field sent as `null`. Also refused now: a conversation title that is not text,
  `null` for `sync_interval` or `limit`, spaces around a member's `user_id`, and JSON that is not
  plain UTF-8. A webhook secret with a letter outside ASCII, which also answered 500, is now
  compared like any other.
- **`eval_answers.py draft` writes JSON.** It wrote YAML, which its own review page cannot open.
- **`eval_answers.py run` records a failure when the embedding model does not answer.** It
  counted the question as a passage that search had missed.
- **Keyword search returns the same passages for the same question.** Many passages score
  equally, and which of them were kept could change when an unrelated document was added.
- **Chat says so when your documents could not be searched.** With the embedding model down,
  retrieval returned an empty list, so the chat answered from the model alone and told it no
  documents matched. The question is now refused, with the reason and the choice to turn RAG
  off. An API client gets a 503 with that message where it got an ungrounded answer.
- **Right answers on a host that just booted.** For the first 30 seconds after a boot the GPU
  list was empty, and for the first 5 the health check called a working database down.
- **`RATELIMIT_GENERAL` works.** Routes without a limit of their own had none at all, although
  the documentation promised 60 requests a minute. A client that calls one path more often
  than that now gets a 429, and that includes a webhook connector: a sender that pushes more
  than 60 events a minute and does not retry loses some. Raise the setting if you need more. `/api/health` and
  `/api/status` stay unlimited. When Redis is down, limits are counted in memory instead of
  failing the request.
- **Sign out works before the page has finished loading.** The link needed a script, so on a
  slow connection an early click did nothing and the session stayed open. It is a plain form
  now. A browser also loses its session cookie when the server cannot revoke the session;
  before, it landed on the login page still signed in.
- **A synced document keeps its own name.** Connectors stored every file under a random
  temporary name (`tmpab12cd.docx`), so each change added another document and a deletion at
  the source removed none. Documents already stored under such a name are not renamed; retire
  them by hand after the next sync. A file whose name another document in the workspace
  already has, such as an upload or a file in another folder, is stored beside it as
  `name (1a2b3c4d).docx` and never replaces it. A file renamed at the source renames its
  document. Uploading over a synced document makes it an upload, which no sync touches.
- **A local folder that cannot be read no longer empties the workspace.** An unreadable folder
  looked like an empty one, so every document from it was retired. The sync now fails and is
  tried again, also when an unmounted volume leaves an empty folder behind. An unreadable
  subfolder keeps its documents while the rest syncs.
- **The log no longer holds what people ask.** Questions, answers, passages, tool arguments and
  memories stay out of it at every level; it records lengths and names instead.
- **A setting that could not be saved says so.** The settings and models pages reported success
  when the state file could not be written, and a restart undid the change.
- **One unreadable memory no longer loses the rest.** When the model gave a memory a confidence
  that is not a number, the memories after it were dropped; now only that one is skipped.
- **One failing connector no longer stops the others.** An unexpected error in a sync ended
  the worker until the next restart.

## [3.9.0] — 2026-12-03

The subtraction release. Three subsystems that were off by default or did nothing are removed
on usage grounds, not measurement (DEL-3): the cloud fallback, the agent layer, and three
settings nothing read. An unused subsystem costs more than its recovery from git would.

A minor, by the policy's test that an upgrade asks nothing of the operator, on the same
reasoning as 3.8.0. It removes settings and response fields, which the policy's examples list
as major; none needs any action. Every removed setting was off by default and is now ignored,
and the removed fields described features that never ran unless switched on.

**Upgrading from 3.8.0.**

- No migrations. The `documents.local_only` column stays, unused.
- Sixteen settings are ignored and can be removed from `.env`: the seven `CLOUD_*`
  settings, the eight agent and model-router settings, and `MODEL_ALLOW_OVERSIZED`.
- If `CLOUD_API_KEY` was set, the key is no longer read and can be revoked at the provider.
- A Prometheus alert or Grafana panel on `llm_cost_usd_total` goes quiet; the bundled
  dashboard's "Cloud spend" panel is gone.
- An API client reading a chat's `model_used`, `tool_trace` or `partial_results`, a plan's
  `tools`, or `/api/status`'s `model_router`, `aggregator_agent` and `model_routing` no
  longer finds them.

### Changed

- **Dependencies: minor and patch updates (#578),** httpx 0.29.0, pypdf 7.2.0, pymupdf 2.2,
  markdown 3.11.4 and reportlab 5.1.2. httpx is a `0.x` minor, which the drift report counts
  as breaking; the Ollama client and `safe_fetch` both run on it, and the full CI set passed.
- **CI actions (#577):** the three `codeql-action` steps together to 4.39.5,
  `cosign-installer` 4.1.4 and `sbom-action` 0.24.4.

### Removed

- **The cloud fallback (DEL-3c).** When the local model's answer looked like a refusal, chat
  sent the question and its retrieved context to a cloud model on an OpenAI-compatible
  endpoint. That conflicts with LocalChat's local-first premise, and it was off by default.
  `src/llm_client.py`, the refusal detection and routing in chat, and the `cloud` badge on an
  answer are gone, with the settings `CLOUD_FALLBACK_ENABLED`, `CLOUD_BASE_URL`,
  `CLOUD_API_KEY`, `CLOUD_MODEL`, `CLOUD_TIMEOUT`, `CLOUD_PRICE_INPUT_PER_MTOK` and
  `CLOUD_PRICE_OUTPUT_PER_MTOK`. ADR-4, which chose how the fallback reached a provider, is
  withdrawn. The `documents.local_only` column, which kept a document from that path, stays,
  unused, because migrations are additive; a contribution to the global tier no longer copies
  it. **Upgrading:** the seven settings are ignored and can be removed from `.env`; an API key
  in `CLOUD_API_KEY` is no longer read, so it can be revoked at the provider. A chat's `done`
  event no longer carries `model_used`. `/api/metrics` no longer has `llm_cost_usd_total`, so
  a Prometheus alert or Grafana panel on it goes quiet; the bundled dashboard's "Cloud spend"
  panel is removed.

- **The agent layer (DEL-3b).** `src/agent/`: the aggregator, which fanned retrieval out to
  tools in parallel with retries (`AGGREGATOR_AGENT_ENABLED`, `AGENT_MAX_RETRIES`), the
  `ToolRouter` it dispatched through, with its own MCP branches, and the rule-based model
  router (`MODEL_ROUTER_ENABLED`, `MODEL_FAST`, `MODEL_BASE`, `MODEL_LARGE`, `MODEL_CODE`,
  `MODEL_VISION`). Both switches were off by default, so every chat already took the direct
  pipeline. ADR-6 recorded them as a pipeline wearing agent vocabulary; it stands, amended. The
  MCP servers stay, and chat still reaches them through `MCP_ENABLED`. The planner no longer
  asks the model for a `tools` list, which nothing read and the chat showed as badges for tools
  that never ran. A user's model override is unchanged. **Upgrading:** the eight settings are
  ignored and can be removed from `.env`. `/api/status` no longer carries `model_router` or
  `aggregator_agent` under `features`, nor a `model_routing` block, a chat's plan no longer has a
  `tools` field, and its `done` event no longer carries the aggregator's `tool_trace` and
  `partial_results`.

- **Three settings nothing read (DEL-3a).** `MODEL_ALLOW_OVERSIZED` was documented as letting
  a model that will not fit through "the guard", but that guard had no caller and went as dead
  code in #485: the fit check is advisory, the Models page disables activating a model that
  will not fit, and the server refuses none. `QUERY_EXPANSION_ENABLED` and
  `MAX_QUERY_EXPANSIONS` outlived the query expansion they configured. Removing them changes
  no behaviour. **Upgrading:** remove `MODEL_ALLOW_OVERSIZED` from `.env` if it is set; it was
  already ignored. The two query-expansion settings were never read from the environment.

## [3.8.0] — 2026-11-28

The answer-quality release, from P2-3's evaluation on a private corpus: answers that carry the
passage's specifics, say when the documents do not state the fact asked for, and draw on chunks
only the full-text search found. GraphRAG, off by default and measured to change nothing, is
removed.

A minor, by the policy's test that an upgrade asks nothing of the operator. It does remove a
setting and an endpoint, which the policy's examples list as major; neither needs any action:
a leftover `GRAPH_RAG_ENABLED` is ignored, and the ontology endpoint returned nothing with
GraphRAG off and had no caller in the UI, MCP servers or plugins.

**Upgrading from 3.7.0.**

- No migrations. The `entities` and `entity_relations` tables stay, unused.
- Answers are longer, so they take longer to stream.
- Reranking a wider pool costs CPU time per question; `RERANK_CANDIDATES=12` restores the
  previous behaviour.
- `GRAPH_RAG_ENABLED` is ignored and can be removed from `.env`.
- An API client calling `GET /api/workspaces/{id}/ontology` now gets 404, and
  `/api/status`'s `features` no longer carries `graph_rag`.

### Changed

- **Chat answers from documents are complete, not concise.** The RAG system prompt asked for
  answers "directly and concisely", and a 3B and a 14B model both answered in a median of
  about 45 words, leaving out the numbers, dates, conditions and responsibilities the passages
  held. It now asks for those specifics, for passages to be combined when a question needs it,
  and for a partial answer to say what the documents do not cover; it refuses only when nothing
  in the context is relevant. A simple question still gets a short paragraph. The web-search
  prompt and the prompt-injection rule are unchanged. **Upgrading:** answers are longer, so they
  take longer to stream.

- **An answer says when the documents do not state the fact asked for.** Most wrong answers
  found the right document and used the wrong part of it: a neighbouring row of a spreadsheet,
  another product's paragraph. The RAG prompt now tells the model to check that a value is
  stated for exactly what was asked, and otherwise to say which part the documents do not
  state. On the evaluation corpus, three confidently wrong answers became honest ones; one
  correct answer also gained an unneeded "I don't have that information".

- **Dependencies: 14 minor and patch updates (#573),** among them FastAPI 0.165, pydantic
  2.14.4, pypdf 7.1.1 and onnxruntime 1.32. onnxruntime is the package whose 1.29.0 shipped an
  image that died on start (LESSONS_LEARNED Ch. 17); `docker-smoke` booted this one.

### Removed

- **GraphRAG.** Entity extraction at ingest and 1-hop query expansion (`src/graph/`), the
  `GRAPH_RAG_ENABLED` setting, the `GET /api/workspaces/{id}/ontology` endpoint that read its
  entities, and the spaCy dependency. It was off by default, and on two corpora it reached at
  most 2 questions in 20 and changed no ranking (DEL-2). The `entities` and `entity_relations`
  tables stay, unused, because migrations are additive. **Upgrading:** remove
  `GRAPH_RAG_ENABLED` from `.env` if it is set; it is now ignored. The image is smaller.

### Fixed

- **Settings opens for users who are not admins.** Since v3.4.0 the page answered 500 to every
  non-admin: the R-6 fix stopped handing them the admin statistics, and the template still read
  them. An admin whose statistics could not be gathered got the same error. The Observability
  and RAG Parameters tabs are now rendered for an admin only, so a user sees Appearance, Memory
  and Account, and the page no longer polls admin endpoints it cannot read.

- **Hybrid search finds what only the lexical arm matched.** A chunk the full-text search found
  but vector search did not return was blended as if its semantic similarity were zero, so it
  ranked below every semantic hit and never reached the answer. It now carries its real
  similarity. And the cross-encoder, which ranks better than the blend, now chooses the
  `RERANK_TOP_K` chunks from `RERANK_CANDIDATES` (default 36) rather than scoring only the
  blend's top `RERANK_TOP_K`. On a private 105-question corpus the answering passage now reaches
  the model for 67 questions instead of 52, and Word, PowerPoint and Excel documents gain most.
  **Upgrading:** reranking more candidates costs CPU time per question; set
  `RERANK_CANDIDATES=12` for the previous behaviour.

## [3.7.0] — 2026-11-17

The plugin contract's release: a manifest and services (PC-1), hooks and a core scheduler
(PC-2), and a reference plugin (PC-3). It also stops a malformed id, in a path or a request
body, from answering 500. A minor, because it adds features.

**Upgrading from 3.6.0.**

- No migrations.
- `plugins/example_plugin.py` is removed, so its `word_count` and `reverse_text` tools are no
  longer offered to the model.
- A plugin manifest naming `on_route_mount`, or naming a hook without defining its function,
  now disables that plugin. A plugin without `setup()` still loads, listed as legacy.
- The weekly reranker fine-tune runs on the new core scheduler, so it can start up to
  `SCHEDULER_TICK_SECONDS` (default 3600) later than before.
- An API client that sent a malformed id now gets a 400 or 422 instead of a 500.

### Added

- **Plugins get a manifest and services (PC-1).** A plugin defines `setup(services)` and
  registers its tools through `services.tools.register`, importing nothing from `src`. Its
  manifest declares how far its retrieval reaches (`PLUGIN_SCOPE`), who may use it
  (`PLUGIN_MIN_ROLE`) and its settings (`PLUGIN_CONFIG`, read from
  `PLUGIN_<PLUGIN>_<KEY>`). `services.retrieval` searches only the workspace the request was
  authorised for. The core enforces the minimum role: a tool is not offered to a caller below
  it, and is refused if the model names it anyway. A malformed manifest disables that plugin
  alone. **Upgrading:** nothing to do. A plugin without `setup()` still loads as before, now
  listed as legacy in `/api/plugins` with a warning in the log.
- **Plugins can react to the core through hooks (PC-2).** A plugin names a hook in
  `PLUGIN_HOOKS` and defines a function of that name: `on_document_ingested` after every
  ingest, by upload or connector; `on_scheduler_tick` from a new core scheduler, every
  `SCHEDULER_TICK_SECONDS` (default 3600); `on_tool_invocation` after a permitted tool ran. A
  subscriber that raises is logged and skipped. **Upgrading:** a manifest naming
  `on_route_mount`, or a hook without its function, now disables that plugin;
  `on_route_mount` is not offered yet.
- **A reference plugin (PC-3).** `tests/fixtures/plugins/_echo.py` uses every service and
  hook and nothing else, and a test drives it through the real loader and tool loop. It is
  where a plugin author starts. **Upgrading:** `plugins/example_plugin.py` is removed, so its
  `word_count` and `reverse_text` tools are no longer offered to the model.

### Changed

- **The weekly reranker fine-tune runs on the core scheduler.** It is the scheduler's first
  subscriber and runs on the first tick a week after its last attempt, so up to
  `SCHEDULER_TICK_SECONDS` later than the timer it replaces.

### Fixed

- **A malformed id is the caller's mistake, not a server error.** A path id that is not a
  UUID reached Postgres, which refused it, and the route answered 500 on about thirty
  routes, from users and workspaces to conversations and connectors. Such an id is now a
  422 before the route runs, as an integer id already was. The workspace guard answers
  400 to a workspace named in a header, query or body that is not a UUID in canonical
  form; Python reads `urn:uuid:` forms that Postgres refuses. An admin creating a user or
  granting a membership with a `workspace_id` that is not a UUID gets a 400, not a 500, and
  a chat naming one in `additional_workspace_ids` a 422. A path id follows the guard's rule:
  canonical form, either case.
- **The same for ids in a request body.** A chat's `conversation_id` in `urn:uuid:` or braced
  form is a 422, not a 500. A rating whose `conversation_id`, `message_id`,
  `source_chunk_ids` or `correct_doc_ids` has the wrong type, and an annotation whose
  `conversation_id` is not a UUID, are a 400 before anything is looked up.
- **A failing plugin no longer leaves tools behind, and a reloaded one can be unloaded.** A
  plugin that raised after registering a tool kept that tool. A reload recorded none of the
  plugin's tools, so unloading it afterwards left them registered. And a loader given an
  empty registry used the global one instead, since an empty registry is falsy.

### Security

- **`pypdf` 7.0.1** (#550), a major version carrying hardening against crafted PDFs: stricter
  image size limits, bounded XFA form decoding, and refusing object streams whose offsets do
  not increase. `pypdf` parses every uploaded PDF. 7.0 drops Python 3.9 and
  `cryptography<43`, neither of which this image uses.
- **`dnspython` 2.9.2** (CVE-2026-128089) and **`opentelemetry-api` 1.45.2**
  (CVE-2026-126360). Both come in transitively, through `email-validator` and `fastapi`; the lock
  was recompiled for these two packages only.

## [3.6.0] — 2026-11-11

The release of the QP-9 review's open findings (QP-10): R-8 to R-12 and item 13 are fixed,
along with four found by the separate reviews of those fixes. It also replaces `litellm`
with a direct OpenAI-compatible client (QP-11, ADR-4). A minor rather than a patch, because
`main` carries that feature; see `CONTRIBUTING.md`.

**Upgrading from 3.5.0.**

- A deployment that uses the cloud fallback must set `CLOUD_BASE_URL` (for OpenAI,
  `https://api.openai.com/v1`) and drop any `provider/` prefix from `CLOUD_MODEL`.
  `CLOUD_PROVIDER` is no longer read.
- Migration 0024 (additive: `users.tokens_valid_after`) applies at startup.
- The image keeps the settings page's values and fine-tuned rerankers on a new `app_data`
  volume. Values held in the old container are not carried over, so set them once more
  after the upgrade (see Changed).

### Security

- **A rating or annotation names only what the caller can reach (R-8).** Feedback and annotations stored any conversation, message or chunk id they were given, and a rating's `chunk_stats` row blocks a document's purge, so a viewer could make another workspace's document un-purgeable. Each id is now looked up in the caller's scope first, and a miss is a 404 that writes nothing. Chunks of the global tier stay ratable, since a hybrid answer cites them. The chat's rating buttons now send the active workspace, which they never did.
- **`litellm` is gone from the image (QP-11, ADR-4).** It carried CVE-2026-114612, in a
  proxy server LocalChat never ran, and every fixed version pulls `boto3` into the image.
  The `pip-audit` suppression for it is removed; `SECURITY.md` item 12 is resolved.
- **The image's code is no longer writable by the process that runs it (R-11).** The source and the virtual environment were owned by uid 65532, so code execution in the app could persist by rewriting a module. Both now belong to root. The runtime user writes only `/app/logs`, `/app/uploads` and a new `/app/data`.
- **The public webhook receiver no longer reveals which connector ids exist.** It answered
  404 for an unknown id and 400 for a connector of another type before checking the secret,
  so an anonymous caller could probe for ids and for which were webhooks. Every refusal
  before the secret is proven is now the same 403. Found by the separate review of #528.
- **Retrieval no longer consults the query cache.** Its key names no workspace, knowledge
  tier or document filter, so a hit would have served one workspace's results to another.
  The path was never reached (`_get_app_cache()` returns `None`), which is why it is
  removed rather than fixed: re-enabling it would have reopened the leak. Found by the
  separate review of #527.

### Fixed

- **A question the planner splits keeps the chat's restrictions.** Multi-hop retrieval
  passed neither the chosen sources nor the additional workspaces to its sub-questions, so
  a chat narrowed to some documents searched the whole workspace whenever the planner
  judged a question multi-hop (ADR-6 recorded it). Its citations also lacked the tier, so
  a global contribution was cited as a workspace document. Workspace isolation itself held.
- **A global contribution is never mistaken for a document without a workspace.** Both have
  no `workspace_id`, so an upload naming no workspace, an admin's workspace-less connector,
  or the re-ingest worker could update a contribution in place, and every workspace reads
  the tier. The worker also picked contributions as stale and tried to re-read a source
  file they do not have. Found by the separate review of #528.
- **A workspace's ontology counts only its live documents.** `workspace_ontology` counted
  the entities of retired documents, and of chunks a re-ingest had retired. Found by the
  separate review of #527.

### Changed

- **The cloud fallback talks to an OpenAI-compatible endpoint directly.**
  `OpenAICompatibleClient` posts to `{CLOUD_BASE_URL}/chat/completions` over `httpx`.
  `CLOUD_BASE_URL` replaces `CLOUD_PROVIDER`; `CLOUD_TIMEOUT` sets the request timeout.
  The cost counter `llm_cost_usd_total` now comes from `CLOUD_PRICE_INPUT_PER_MTOK` and
  `CLOUD_PRICE_OUTPUT_PER_MTOK`; without both, only tokens are counted. A provider that is
  not OpenAI-shaped (Anthropic's native API, Vertex) is no longer reachable, as ADR-4
  accepted.
- **Settings and fine-tuned rerankers live in `/app/data`, on a new `app_data` volume.** `STATE_FILE` (new, default `app_state.json`) and `RERANKER_MODEL_PATH` point there in the image, and a fine-tune now writes its versions beside `RERANKER_MODEL_PATH` instead of a fixed `./models/reranker`. The active model and RAG parameters therefore survive a container recreation, which they never did. **Upgrading:** the settings page's values held in the old container are not carried over; set them once more after the upgrade. A fine-tuned reranker in the old container's `/app/models` is likewise left behind and falls back to the base model until retrained; promoting or rolling back to a version trained there is refused rather than marked active. Host runs are unchanged.
- **A purge destroys only what was retired first (R-9).** The single-object purges of a
  document, conversation, workspace, connector and user checked references and nothing
  else, so a live row could be hard-deleted in one call, skipping the reversible step
  before it, and the only active admin could be purged. Each purge now locks the row and
  refuses unless it is retired: a live row is a 409, a missing one a 404 (a missing
  document used to report success, a missing connector a 409 about synced documents).
- **Every installation-wide scope carries a reason (R-5b).** A unit test walks `src/`, `mcp_servers/` and `plugins/` and fails on a function that passes `ALL_WORKSPACES` without a recorded reason, on a reason whose function no longer passes it, and on an import that renames it. The 44 functions that pass it today were each checked against every caller that can reach them; none lets a workspace user reach another workspace's rows.
- **GraphRAG's query expansion reads only the caller's workspace (R-12).** Entities are shared across workspaces, so with `GRAPH_RAG_ENABLED` on, the 1-hop lookup added names that co-occurred in any workspace's documents, retired ones included, to the caller's query. A co-occurrence now counts only through a live document of the scope. GraphRAG is off by default.
- **A password change ends the account's other sessions (`SECURITY.md` item 13).** A
  session opened before the change, on another device or by whoever knew the old password,
  kept working until its token expired. Changing your own password, or an admin resetting
  it, now refuses every token issued before the change; the user who changed it gets a new
  session in the same response. A refused session answers 401 "Session is no longer
  valid", which is also what a deactivated or retired account now gets (it was "Account is
  not active"). Migration 0024 adds `users.tokens_valid_after`.
- **The admin user routes validate what they are sent (R-10).** Creating, updating and
  granting took the request body as a raw dict. An update wrote any `role` string, and
  `"is_active": "false"` passed the last-admin rule as a string and was stored as false,
  which could deactivate the last administrator. A non-string username or workspace id was
  a 500. Each body is now a Pydantic model, refused with a 400 naming the field. The rule
  also counted deactivated admins, so the last active one could be deactivated while a
  deactivated one existed; it now counts active admins.

## [3.5.0] — 2026-10-31

The release that closes the quality plan's maturity target (Initiative 12). All six
maturity exit criteria hold on `main`: honest coverage with an enforced floor, `e2e` and
`retrieval-gate` required, a written security-release policy, signed images with an SBOM
and provenance, strict typing on every service and repository, and the QP-9 review
triaged. The re-audit runs against this tag. The review's open findings (R-8 to R-12,
item 13) are QP-10 and are listed in `SECURITY.md`.

**Upgrading from 3.4.0.** No migrations and no configuration changes. Images from this
release on are signed; verify one before deploying it, as `docs/DEPLOYMENT.md` shows.

### Security

- **`pypdf` 6.21.2 → 6.21.4** (#515), for seven advisories published on 2026-10-31
  (CVE-2026-119203 to CVE-2026-119209). `pypdf` parses every uploaded PDF. Released the
  same day, inside the 7-day policy.

### Added

- **Published images are signed, with an SBOM and build provenance** (QP-8). Every image
  pushed to `ghcr.io/jwvanderstam/localchat`, from `main` or a release tag, is signed with
  cosign (keyless, through the workflow's GitHub identity) and carries two attestations:
  an SPDX SBOM made by syft, and SLSA build provenance. All three name the image's digest.
  `docs/DEPLOYMENT.md` shows how to verify them with `cosign verify` and
  `gh attestation verify`. Images published before this release are unsigned.
- **A release tag must match `APP_VERSION`.** Tags stay manual, by decision: release-please
  needed a token with more rights than the workflow's own and would overwrite the
  hand-written changelog. The publish workflow now refuses a `v*` tag that disagrees with
  `APP_VERSION` before it builds anything.

### Changed

- **Every service is held to strict typing** (maturity criterion 5). `chat`, `admin_stats`
  and `logs` joined the other services and the repositories on `pyproject.toml`'s strict
  mypy list, and a test now fails when a module in `src/services/` or a repository in
  `src/db/` is left off it. No behaviour change.

## [3.4.0] — 2026-10-30

The release that answers the QP-9 security review. Every database path now names its
workspace, and the database itself refuses one that does not (QP-5, ADR-5's option B).
Routes reach the database only through services (QP-4, ADR-7). The review's findings
R-1 to R-4, R-6 and R-7 are fixed; R-5's matrix now runs as an owner as well as an editor.
The open findings are listed in `SECURITY.md`. The quality plan's maturity target and the
re-audit move to v3.5.0: v3.4.0 ships the fixes within the 7-day security policy.

**Upgrading from 3.3.0.** No configuration changes. Migrations `0022` and `0023` apply at
boot. `0023` forces row-level security on the ten workspace tables. Two behaviours change
for operators:
- A deactivated or retired user's session is now refused (401) at its next request. It no
  longer runs until the token expires.
- A connector's delete event no longer retires a document that connector ingested before
  migration `0004` recorded `source_id`. Retire such a document by hand.

### Security

- **`GET /api/documents/stats` reads only the caller's workspace** (QP-9 review, R-1, High).
  Its `chunk_statistics` opened an all-workspaces transaction and returned three random chunk
  previews from every workspace, retired documents included, to any viewer or workspace API
  key. It now takes the authorised scope like its sibling counts and skips retired documents.
  `tests/integration/test_chunk_statistics_scope.py` runs it next to a second workspace and a
  retired document.
- **Chat refuses a conversation outside the caller's workspace** (QP-9 review, R-3). A
  `conversation_id` in the request was trusted: both turns were appended to it on an
  all-workspaces connection, so a viewer of one workspace who knew a conversation id in
  another wrote into its history, and memory extraction then read that turn as the other
  workspace's user. The id is now checked against the authorised scope before retrieval
  (404), and a message is written only into a live conversation in that scope.
- **`dnspython` 2.8.0 → 2.9.1** (CVE-2026-114605): a crafted DNS message could make name
  decompression spin on compression-pointer chains. It reaches the image through
  `email-validator`.
- **A connector's sync history and manual sync are scoped** (QP-9 review, R-7). Both took
  the id alone, so the owner of any workspace could read another workspace's sync errors
  and start a sync that spends that connector's owner's OAuth token. Each now finds the
  connector in the caller's workspace first, and answers 404 when it is not there.
- **The active-workspace routes answer only for a member.** `GET /api/workspaces/active`
  (header) and `POST /api/workspaces/switch` (body) needed only a session, then returned
  whichever workspace was named, its system prompt included. Both now need `ws:viewer` on
  it. Found by R-5's new probes.
- **The object-authorisation matrix runs as an owner too, and probes ids outside the path**
  (QP-9 review, R-5). As an editor only, every owner-guarded route was refused by the role
  check before the scope was consulted, which hid R-7. Ids in a body or header are probed
  beside a control that the caller's own are admitted; R-8's three open cases are strict
  xfails. Annotating a chunk outside the scope now answers 404 instead of 500.
- **A connector's delete event retires only what that connector ingested** (QP-9 review,
  R-2, High). The sync worker retired every live document with the event's filename, in
  every workspace and in the global tier. Any user could create a workspace, add a webhook
  connector and name a filename. The delete now matches the filename, the connector's id and
  its workspace, runs in that workspace's scope, and records the connector's creator as
  `deleted_by`. A connector with no workspace retires nothing. A document a connector
  ingested before `source_id` was recorded (migration 0004) is no longer retired by that
  connector's delete events; retire it by hand.
- **`litellm` CVE-2026-114612 is suppressed in `pip-audit`, not fixed.** The flaw is in
  LiteLLM's proxy server, which LocalChat never runs; it uses two SDK functions. Every fixed
  version pulls `boto3` into the image, which ADR-4 rules out, so the suppression holds
  until ADR-4 replaces `litellm`. Reasoning in `SECURITY.md` item 12.
- **The Settings page carries admin stats for an administrator only** (QP-9 review, R-6).
  `GET /settings` needs no session, since every user changes their own password there, and
  it rendered the version, active model, health and installation-wide totals into the HTML
  for anyone, including an unauthenticated caller. `/api/settings/stats` refused the same
  data to non-admins. The page now gathers it only when the caller's database role is admin.
- **Access ends when the account or the workspace does** (QP-9 review, R-4). The three
  lookups every guard reads its answer from ignored whether the user was still active and
  whether the workspace was still live: a deactivated user kept their workspace roles and a
  deactivated admin stayed admin until the token expired, a retired user kept every
  membership, and a retired workspace stayed open to its members and its API keys
  indefinitely. `users.get_role` now requires an active user, `members.role` a live active
  user in a live workspace, and `api_keys.resolve` a live workspace. A deactivated or
  retired user's token is now refused outright (401 "Account is not active"), which also
  closes the routes that ask only for a session, such as creating a workspace. When the
  database cannot answer, the session is not ended for it; revocation fails closed there.
- **The database refuses a query that names no workspace** (QP-5 step 3, ADR-5's option B).
  Migration `0023` drops `0021`'s transition policy, which let the application's own login
  read and write every row on an unscoped path, and forces row-level security on the ten
  workspace tables, so the owner is bound too. A path must name a workspace or the explicit
  all-workspaces flag; one that forgets gets no rows, from the database, not from a code
  review. A superuser still bypasses row-level security, as Postgres always allows.

- **filelock 4.2.1 and pypdf 6.21.2**: three CVEs in each (filelock CVE-2026-112907,
  -112913, -112940; pypdf CVE-2026-115572, -115580, -115585). One change, because each
  Dependabot PR failed pip-audit on the other's CVEs. filelock is a transitive dependency of
  huggingface-hub and torch, neither of which caps it below 4.
- **`GET /api/users/me` no longer answers a revoked token with its identity.** It read the
  token without the revocation check, so a session cookie copied before sign-out still
  returned its user id, global and workspace role, and `can_contribute`. A refused token
  now gets the anonymous answer, all null. Found writing the QP-7 replay test.

### Added

- **`/.well-known/security.txt`** (QP-8). Every running instance now says where to report a
  vulnerability: GitHub's private reporting, which is now enabled, or email. RFC 9116 makes
  the file's `Expires` date mandatory and nothing renews it, so a unit test fails 30 days
  before it lapses.
- **A release policy in `CONTRIBUTING.md`** (QP-8): semantic versioning counted from what an
  operator must do, and a security fix released as a patch within 7 days of merging.
- **Security-critical changes get an agent review before they merge** (QP-9).
  `CONTRIBUTING.md` names the paths (`security_fastapi.py`, `services/`,
  `db/connection.py`, migrations, the `Dockerfile`) and the checklist a separate agent
  session reviews a change against. The review is a PR comment: no human reviewer, no
  `CODEOWNERS`, nothing enforced, by the maintainer's decision.
- **No route module reaches the database** (QP-5). The chat route gets a `ChatService` by
  `Depends` instead of handing the database to chat's functions, and the settings page's
  statistics moved to `services/admin_stats.py`. The ratchet that counted route-level
  database access is at zero. `Database` itself stays, as the connection pool holding the
  repositories (ADR-7, amended).
- **Every database path names its scope** (QP-5 step 2). The 47 repository methods that
  touched a row-level-security table on an unscoped connection now open it with the
  workspace they read or write, or with the explicit all-workspaces flag. Workspace writes
  (ingest, new conversations, memories, connectors, API keys) now run under the workspace
  policies. A ratchet keeps the count at zero.
- **An explicit all-workspaces flag for the database** (ROADMAP QP-5 step 1, ADR-5).
  `get_connection(scope=ALL_WORKSPACES)` now sets `app.all_workspaces` for its transaction,
  and migration `0022` adds a policy on the ten row-level-security tables that admits
  such a transaction, for any role but the workspace-scoped one. Nothing changes yet:
  migration `0021` still admits the application unconditionally. It is what the
  installation-wide paths stand on once `0021` is dropped.

- **The browser suite covers eight paths, up from two** (ROADMAP QP-7).
  `tests/e2e/test_access_paths.py` adds sign-out, a session cookie replayed after sign-out,
  the workspace switch, an admin creating a user with membership, a viewer who cannot
  upload, and a workspace API key that reaches only its workspace. Where the UI hides a
  control, the test asks the server as well.

- **Coverage is measured honestly, with a floor** (ROADMAP QP-6). SonarCloud now gets unit
  and integration coverage combined, with `src/db/` included: 11 of its files were excluded
  before, because the unit suite has no database. The first measurement is 85.68% of
  `src/`, and the workflow fails under 83.6%.

- **The layering is checked in CI** (ROADMAP QP-3, ADR-7). `lint-imports` runs two contracts
  from `pyproject.toml`: routes may not import the database layer directly, and routes,
  services and the database layer form layers. Today's four exceptions are recorded and may
  only shrink. `tests/unit/test_layering_ratchets.py` pins `app.state.db` in routes (81) and
  the import cycles (2) the same way.
- **`core-without-plugins`** (PC-4): a CI job that deletes every plugin and runs lint and the
  fast suite, so a core that depends on a plugin goes red. Not a required check yet.

- **Chat can answer from the global knowledge tier** (ROADMAP GKB-3). A selector beside the
  RAG and Web toggles chooses *Workspace*, *Workspace + shared* or *Shared only*; the
  request carries it as `knowledge_scope` (`local` by default). A citation drawn from
  another project's contribution is tagged "shared globally". A workspace API key asking
  for anything but `local` gets 403 before any retrieval: its scope cannot be widened.
- **The nightly mutation gate covers the service layer** (QP-7). Eleven services join
  `security_fastapi` and `workspace`, each against the test files that build the real
  service, all above the 80% floor. New tests close what the first run exposed, among
  them that an inactive user is refused even with the right password and that no password
  hash leaves the users service.

### Changed

- **The layout-aware PDF extractor moves to `pymupdf` 2.0.** In 2.0 the `pymupdf4llm`
  module ships inside `pymupdf`, and the `pymupdf4llm` package is an empty shim. Dependabot's
  bump of the shim alone (#497) dropped `pymupdf` from the lock. The loader then fell back to
  pdfplumber without an error, and every check stayed green. `requirements.in` now pins
  `pymupdf` itself, and `docker-smoke` asserts that `pymupdf4llm.to_markdown` is in the image.
- **`DocumentProcessor` is composed, not inherited** (QP-5). The three mixins it was built
  from are now plain classes, `Loader`, `Chunker` and `Retriever`. The processor holds one of
  each (`.loader`, `.chunker`, `.retriever`) and delegates their public methods, so its callers
  do not change. No behaviour changes.
- **Users and sign-in go through a service** (ROADMAP QP-4, first of seven aggregates).
  `auth_routes` no longer touches the database: it asks for a `UsersService`, which owns
  the last-administrator and last-owner rules and the password checks. The SQL moved
  verbatim into `UsersRepository` and `RevokedTokensRepository`, held on `Database` until
  QP-5 removes it. The new modules are type-checked strictly. No behaviour changes.
- **Workspaces, members and API keys go through a service** (QP-4, second aggregate).
  `workspace_routes` asks a `WorkspacesService` for everything except ontology and
  suggestions, which move with their own aggregates. The SQL moved verbatim into
  `WorkspacesRepository`, `WorkspaceMembersRepository` and `WorkspaceKeysRepository`
  (`db.workspaces`, `db.members`, `db.api_keys`). `app.state.db` in routes is down from 72 to 58,
  and the last-owner refusal now has one implementation instead of two. No behaviour changes.
- **Documents go through a service** (QP-4, third aggregate). `document_routes` asks a
  `DocumentsService` for listing, statistics, chunk context, retiring and purging; the
  SQL moved verbatim into `DocumentsRepository` (`db.documents`). No route module imports
  `src.db` any more, so the import contract has no exceptions left, and `app.state.db` in
  routes is down to 51. The scope guard in `test_object_authorization_matrix.py` now names a
  repository's methods with the attribute that holds them (`documents.retire`), since a short
  name like `retire` is shared with unscoped methods. No behaviour changes.
- **Conversations go through a service** (QP-4, fourth aggregate). `memory_routes` asks a
  `ConversationsService` for paging, reading, exporting, renaming, the document filter,
  retiring and purging; the SQL moved verbatim into `ConversationsRepository`
  (`db.conversations`), which the chat service writes through too. `app.state.db` in routes
  is down to 41. No behaviour changes.
- **Long-term memories go through a service** (QP-4, fifth aggregate).
  `longterm_memory_routes` asks a `MemoriesService` for listing, batch extraction and
  retiring; the SQL moved verbatim into `MemoriesRepository` (`db.memories`), which the
  extractor and the retriever use too. `app.state.db` in routes is down to 36. No behaviour
  changes.
- **Connectors and OAuth accounts go through services** (QP-4, sixth aggregate).
  `connector_routes` asks a `ConnectorsService`, which now holds CONN-1's rules: a
  connector spends only its creator's token, `local_folder` needs a global admin at
  creation and at every config change, and a config is validated by its own class before
  it is stored. `oauth_routes` asks an `OAuthAccountsService`. The SQL moved verbatim into
  `ConnectorsRepository` and `OAuthTokensRepository` (`db.connectors`, `db.oauth_tokens`).
  `app.state.db` in routes is down to 23. No behaviour changes.
- **Feedback, annotations, GraphRAG entities and global-tier contributions go through
  services** (QP-4, seventh and last aggregate). `FeedbackService` (ratings, their
  statistics, and reranker versions), `AnnotationsService` and `ContributionsService`; the
  workspace ontology and suggestions join `WorkspacesService`. The SQL moved verbatim into
  four repositories, so `Database` now composes no mixins at all. Outside the providers
  module, route modules reach the database four times, all named in the ratchet: three
  times handing it to chat's functions, and once for the settings page's totals. No
  behaviour changes.
- **No module import cycles** (QP-4). `config` checks the encryption key itself instead of
  importing the encryption module, which reads its key from `config`; the request-ID
  context variable moved into `logging_config`, which the request-ID middleware already
  imported. grimp finds no cycle in `src/`, and the ratchet now requires none.

### Removed

- **Dead code, found with vulture and checked name by name** against `src/`, the tests,
  the compose files, templates and JavaScript. About 670 lines of `src/` that nothing
  called: `_request_state.py` (Flask's `g`, left from the FastAPI port), 15 settings in
  `config.py` that nothing read (two of them documented in CONFIGURATION.md as if they did
  something), the unused `TOKEN_ENCRYPTION_KEY` constant (the environment alias is still
  read), `MixinHost`, two old token-claims helpers that `resolve_principal` replaced, cache
  helpers, retrieval and ingest methods, entity queries, sanitisation helpers, a logging
  decorator, `load_model_guard` and three Pydantic models. Their tests went with them, as
  did three test files that tested nothing in `src/`: the never-collected
  `tests/unit/__init__.py` workspace tests, `test_db.py` and the `MockDatabase` it tested.
  `MetricsCollector.set_gauge` stays although nothing calls it: removing it means removing
  the `gauges` key from `/api/metrics.json`, which is a change to a public response.

### Fixed

- **The mutation gate counted a mutant that broke test collection as a survivor.**
  `mutmut<3` kills only on exit code 1; a collection error exits 2. The runner now reports
  any failure as 1, so no module's score is understated by them.
- **A connector can no longer be created without a workspace.** A global admin passes the
  workspace guard without naming one, so `POST /api/connectors` with no `X-Workspace-ID`
  inserted and registered a connector with no workspace, then answered 500 when reading it
  back. It is now refused with a 400 before anything is written. Found while moving
  connectors to a service (QP-4).
- **`scripts/bench_concurrency.py --max-canary-ms` now fails the run.** The flag was parsed and
  never checked, so a run by hand with a canary budget could not fail on it. CI was not
  affected: its gate is `tests/perf/test_concurrency_canary.py`, which applies the verdict
  itself.

## [3.3.0] — 2026-10-23

The release that closes Phase 1 of the October 2026 audit plan. Requests no longer run as
the database superuser (S2): the application logs in as `localchat_app`, which owns nothing
and cannot use `COPY ... TO PROGRAM`, run DDL or alter roles. With 3.2.0 this closes every
high-impact finding of that audit (S1 to S7, defects 1 to 3).

**Upgrading from 3.2.0.** Add `PG_APP_PASSWORD` to `.env` before `docker compose up -d`, or
compose refuses to start. Migration `0021` applies at boot. Details below and in
`docs/OPERATIONS.md`, *Database Identities*.

### Security

- **Requests no longer run as the database superuser** (audit S2, ADR-5 amended). With
  `PG_APP_PASSWORD` set, `PG_USER` builds the schema at boot and every request then runs as
  `localchat_app`. That role owns nothing and is not a superuser, so a SQL injection cannot
  reach `COPY ... TO PROGRAM`, run DDL or alter roles. The boot refuses a `localchat_app`
  that holds superuser, `BYPASSRLS`, `CREATEROLE` or `CREATEDB`. Migration `0021` keeps
  unscoped paths working as before through a transition policy; scoped transactions stay
  isolated. QP-4 and QP-5 replace the transition policy with an explicit scope on every path.

### Changed

- **`docker-compose.yml` requires `PG_APP_PASSWORD`.** **Upgrading:** add it to `.env`
  before `docker compose up -d`, or compose refuses to start. Host-run installs without it
  keep the single identity and log a warning. See `docs/OPERATIONS.md`, *Database
  Identities*. The MCP servers still connect as `PG_USER`.

## [3.2.0] — 2026-10-23

The release between two audits. It ships what was built since v3.1.0 on the September
audit's P2 tier and beyond: row-level security as defence in depth for workspace
isolation ([ADR-5](docs/ADR.md)), a retrieval regression gate on every PR, retrieved
content treated as untrusted input, token accounting, and a global knowledge tier that
workspace documents can be contributed to. It also carries the first fixes from the
October 2026 audit (ROADMAP Initiative 12):
- secrets left at their `.env.example` value refused in every environment (S1);
- uniform login timing (S3);
- carrier-grade NAT refused for outbound fetches (S4);
- request-body and Office-file caps (S5);
- no CDN in the script policy (S6);
- a 12-character password minimum (S7);
- changing your own password from Settings.

S2, moving the application off the database superuser, follows in v3.3.0.

**Upgrading from 3.1.0.**
- `ADMIN_PASSWORD` must be at least 16 characters and not a `.env.example` placeholder,
  or the application will not start, whatever `APP_ENV` says. Changing it does not
  change the password of an administrator who already exists.
- Migrations `0017` to `0020` apply at boot. `0017` creates the `localchat_scoped` role
  that row-level security switches into, so the database identity needs `CREATEROLE`, or
  the role created once by hand (see ADR-5). Compose's `postgres` user has it.
- `.env.example` now starts with `APP_ENV=production`, and the nginx overlay forces it.

### Added

- **Change your own password under Settings → Account.** Every signed-in user can do it:
  current password, new password of at least 12 characters, repeated. The route
  `POST /api/users/me/password` existed with no screen. It now identifies the caller
  through `resolve_principal`, so a logged-out token is refused. A wrong current password
  is answered with 400 instead of 401, which the frontend had read as an expired session,
  signing the user out. The route is rate-limited like login.

- **`retrieval-gate`: every PR is scored for whether it moved retrieval** (ROADMAP EV-1).
  `scripts/eval_retrieval.py --fake-ollama --ingest --check` scores the 20 question/source
  pairs against `docs/` with the bag-of-words stub and compares recall@1, recall@5 and MRR
  exactly with `tests/eval/baseline.json`; a PR that is meant to move retrieval commits a new
  baseline (`--write-baseline`) in the same diff. Not yet a required check. The script also
  stopped ranking by position: `retrieve_context` returns results alphabetically, so the
  recall@1 and MRR it reported before — DEL-2's comparisons included — measured the
  alphabet.

- **Documents are held to the code they describe** (ROADMAP P2-7).
  `tests/unit/test_docs_reference_what_exists.py` fails when a current-state document names a
  repository path that does not exist or an `/api/...` endpoint the application does not serve.
  The journal (CHANGELOG, ROADMAP, LESSONS_LEARNED and the other records) is excluded: a stale
  path there is a fact about the past. Deliberate exceptions are listed with a reason, and an
  exception that stops being needed fails too.

- **Answer-level evaluation** (ROADMAP P2-3). `scripts/eval_answers.py` drafts test cases from
  a private document corpus, answers them through the chat's own retrieval and prompt, has a
  local judge model grade correctness and faithfulness, and checks a run against a committed
  baseline; `scripts/eval_review.html` is an offline viewer for reviewing cases and grading
  answers. The first baseline — 105 cases on a 208-document customer RFP and contract corpus —
  is in `tests/eval/answer_baseline.json` with its caveats: the judge is lenient, and it was
  compared against an AI assistant's grades, so human calibration remains open.
  The clearest finding needs no judge: **the source document is never retrieved for 43% of
  questions**, concentrated in office formats (Excel 76%, PowerPoint 67%, Word 52%, PDF 20%),
  and most wrong answers had no answer in their context.
  Measuring it corrected the harness twice: retrieval returns documents alphabetically, so rank
  is now taken from relevance scores, not position; and a local `app_state.json` silently
  overrode the retrieval settings, so the evaluation now pins the defaults and records them.
  **`eval_retrieval.py` ingested only the top level of a corpus folder**, so a real document
  set in subfolders ingested as 4 documents of 274, and every case from a subfolder was scored
  against a database that never held it. It now walks subfolders.

- **Row-level security on the workspace-owned tables** (ROADMAP P2-1b, database half).
  Migration `0017` puts a policy on ten tables — the seven carrying a `workspace_id`, plus
  `document_chunks`, `conversation_messages` and `annotations`, which borrow their parent's —
  keyed on a transaction-local `app.workspace_id`. Written with
  `set_config('app.workspace_id', %s, true)` rather than `SET LOCAL app.workspace_id = %s`,
  because `SET` is a utility statement that takes no bind parameter: the only way to write it
  is to interpolate the one value that decides what the caller can see.
  It also creates a `NOLOGIN` role to switch into, since RLS does not apply to a superuser or
  to a table's owner — without one every policy is inert while every test of it passes.
  `tests/integration/test_row_level_security.py` is the IVP: an unscoped transaction sees zero
  rows from all ten, a foreign scope sees zero, the owning scope sees its own. It creates and
  migrates its own database, because the shared CI one never has the Alembic chain applied and
  the module would otherwise have skipped there.
  **Inert for the application today**, which connects as the owner: the capability is built and
  tested but enforces nothing until the scope is set per transaction. That half needs the
  request scope bound on every guarded route rather than only the chat stream, and is written
  up in the ticket rather than half-done here.

- **ADR-5: workspace isolation is enforced in the database** (ROADMAP P2-1b-i). Records the
  decision for the application half of row-level security — the scope is *passed* to
  `get_connection(scope=)` by the method that already holds it, not bound in a contextvar —
  together with what that commits LocalChat to (shared-schema tenancy as the boundary; the
  operator as installation owner) and what it does not (a single node). The 18 by-id methods
  now hand their scope to the connection, and `test_object_authorization_matrix.py` fails any
  that does not. Migration `0018` grants the application identity `SET` on
  `localchat_scoped`, without which a managed database would refuse the role switch.
  **No behaviour change yet**: `get_connection` accepts the scope and does not act on it until
  the 34 methods still taking `workspace_id: str | None` — retrieval among them — are converted.

- **The object-authorization matrix now runs over HTTP against a real Postgres**
  (ROADMAP P2-2b). `tests/unit/test_object_authorization_matrix.py` walks the AST and
  proves no scoped database call omits `scope=`; every workspace test in
  `tests/integration/` was `MagicMock` throughout, so nothing reproduced the audit's C1
  and C2 the way they were found — through a request. This drives a plain user holding
  workspace A at workspace B's documents, chunks, conversations, memories, annotations,
  connectors and keys: 49 tests, 43 of them one route each.
  The route list is derived from `app.openapi()`, so a route added tomorrow is covered
  tomorrow — `app.routes` is unusable here because this FastAPI version leaves included
  routers wrapped as `_IncludedRouter` with `path=None`, and the naive walk finds zero
  routes while appearing to pass. An unclassified path parameter fails the run rather
  than dropping its routes, and the fixture proves its objects are reachable by their
  owner before any refusal counts, because a 404 is a passing result and an empty
  fixture would otherwise be a flawless green run over nothing. Verified non-vacuous by
  reintroducing C2 on one route: exactly one test went red, naming it.

- **`security-smoke`: the shipped compose, booted and then attacked** (ROADMAP P2-2a).
  Every existing job tests a mechanism in isolation — `test_proxy_trust_is_not_wildcarded`
  drives uvicorn's middleware in-process and has never seen nginx append a header, and
  `docker-smoke` boots `app` with no proxy in front of it. Nothing in CI had ever run the
  two files an operator actually deploys, together. This job boots `docker-compose.yml`
  with `docker-compose.nginx.yml` and `--profile mcp`, then probes over the wire: fifteen
  failed logins from fifteen forged `X-Forwarded-For` addresses must still be rate-limited
  (audit H3), and all three MCP servers must refuse a missing *and* a wrong bearer while
  answering a correct one (audit C3) — the last because with `MCP_AUTH_TOKEN` unset they
  refuse everything, so a refusal alone proves nothing about the token check.
  **Required on `main` since 2026-09-26**, once its own merge (`8e3e32b`) had given it the
  run on the default branch the ruleset needs before it can reference a check. Added ahead
  of the track record the ticket advised waiting for — a deliberate override, recorded in
  ROADMAP P2-2a and in CLAUDE.md beside `docker-smoke`'s and `perf-canary`'s entries. It is
  the only required check that boots eight containers and drives them through TLS, so it
  carries the most flake surface of the six; a probe is never relaxed to clear a red run.
- **`docker-compose.ci.yml`**, the third overlay the job needs, and
  `tests/unit/test_ci_overlay_is_narrow.py`, which stops it growing. Two things a
  GitHub-hosted runner cannot provide: the NVIDIA device reservations on `app` and
  `ollama` — Compose enforces those when it *starts* a container, so a GPU-less host fails
  with `could not select device driver "nvidia"` while `docker compose config` renders
  valid output throughout — and a 9.7 GB Ollama image on top of a ~10 GB app image with
  about 14 GB of runner disk. The overlay replaces exactly those and nothing else, because
  every key it grows is a key the job silently stops testing; the test pins its surface as
  an equality check so an unanticipated key fails too.
  A third runner constraint — `OLLAMA_CPU_LIMIT` 12 and `APP_CPU_LIMIT` 8 against a
  runner's 4 CPUs, which Docker refuses outright — is handled by setting the documented
  env knobs in the job, leaving the compose file itself untouched.

### Fixed

- **A text upload is no longer refused when its first 512 bytes end inside a character**
  (audit defect 1). The check decoded a fixed-size header as if it were the whole file.
- **Creating a user keeps the password as typed** (audit defect 2). It stripped
  surrounding spaces, which login and password change do not, so such a password never
  worked.

- **The Scaleway kill switch sweeps managed PostgreSQL**, which bills hourly and never
  scales to zero; it reported "nothing billable" with one running. And the deployment
  gate's version check reads `APP_VERSION` from the checkout — its literal `3.0.0` had failed
  every correct deployment since 3.1.0. Both found on the 2026-10-06 deployment, which also
  found that Scaleway's Serverless SQL can no longer run the app (DEPLOYMENT_LOG).

- **Row-level security works when the application is not a database superuser.** The
  boot step and migration 0018 granted `localchat_scoped` with `GRANT ... TO CURRENT_USER`.
  Scaleway's managed PostgreSQL refuses that specifier, and a plain grant of a membership the
  role's creator already holds leaves it without SET, so every workspace-scoped transaction
  was refused. Both now grant `WITH SET TRUE` to the user by name. Compose and CI connect
  as a superuser, which needs no membership, so neither could see it; it was found by
  deploying. Scaleway's *Serverless* SQL Database cannot run P2-1b at all — its identity
  may not create roles — so a Scaleway deployment needs its managed PostgreSQL.

- **`eval_retrieval.py --compare` scores the product's settings, not a checkout's.** Only the
  gate pinned away the settings page's persisted overrides (`app_state.json`); a comparison
  run from a checkout whose settings page had been used measured that checkout's
  `TOP_K_RESULTS`. Every path now pins them. Re-running DEL-2 with it, by relevance: GraphRAG
  expansion still changes nothing, and the reranker lifts neither `docs/` nor the private
  P2-3 corpus (see PRODUCTION_PLAN, DEL-2).

- **Hybrid search's lexical arm fires on questions again — it barely did.** It searched with
  `plainto_tsquery('simple', question)`, which ANDs every word and, under the `simple`
  configuration, keeps stop words: a chunk matched only if it held all of "how do i restore
  the database from a backup". On the P2-3 private corpus it fired on 4 of 105 questions; on
  the retrieval-eval set, 1 of 20. Hybrid search was semantic-only for anything phrased as
  a question. It now ORs the question's content words (`src/utils/text.py`), still under
  `simple` so the stored tsvector matches, and `ts_rank_cd` still rewards matching more of
  them. Measured on the P2-3 corpus with real models, default settings and the reranker on:
  the arm fires on 105 of 105, source@5 0.562 -> 0.590, MRR 0.479 -> 0.492, source@1
  unchanged at 0.410. Found by EV-1's proof run: zeroing the lexical weight changed nothing.
- **`scripts/eval_answers.py run` failed on its first case since #406**, which made
  `retrieve_context`'s scope a required argument and left this call without one. It scores
  the whole eval corpus, as before.

- **With `AGGREGATOR_AGENT_ENABLED=true`, chat retrieved nothing from the workspace's
  documents.** The retrieval tools read the request's workspace from a contextvar (P0-2),
  and two things kept it from them: the chat route bound it only for the SSE stream, after
  retrieval had already run, and `AggregatorAgent` dispatched its jobs on a
  `ThreadPoolExecutor`, which does not carry contextvars. Every `local_docs` job raised
  `ScopeUnavailableError` in its worker and came back empty, marked partial. It failed closed —
  no other workspace's data was reachable — and the flag is off by default. The route now
  binds the scope around retrieval, and each job runs in a copy of the caller's context;
  `tests/unit/test_aggregator_carries_request_scope.py` pins each half separately.

- **Two routes answered 200 for an object outside the caller's scope**, where P0-1's
  acceptance asks for 404. Neither disclosed anything — both scoped correctly — so this is
  a contract fix, not a leak being closed.
  `GET /api/conversations/{id}/documents` *intended* to refuse: it checks
  `if filenames is None`, and that branch was unreachable because
  `get_conversation_document_filter` was typed `list[str]` and returned `[]` for a missing
  row. It now returns `None` when no conversation is in scope, which is what the sibling
  `get_conversation_messages` has always done ("out of scope reads as not found"). Its one
  internal caller, `src/services/chat.py`, coalesces to `[]`: a conversation the scope
  cannot see means retrieval is unfiltered, as it was before any filter existed.
  `GET /api/chunks/{chunk_id}/annotations` now resolves the chunk through the already-scoped
  `get_chunk_by_id` and 404s when it is not in scope. `get_annotations_for_chunk` joins on
  the document's workspace and never leaked rows, but answering 200 for someone else's chunk
  still confirmed it exists, and left the route unable to say "no such chunk" at all.
  Found by P2-2b's matrix, which held both in `_DISCLOSES_NOTHING` with an assertion that
  their payload stayed empty. Fixing them made those assertions fail — which is what that
  mechanism is for — so the rows are gone and the refusal matrix now covers 45 routes rather
  than 43. Reverting either fix fails exactly its own case.

- **`docker compose --profile mcp up` could not start two of the three MCP servers.**
  The runtime image pins `ENV APP_ENV=production` (`Dockerfile`), so every container built
  from it is in production mode whatever compose says, and `src/config.py` raises
  `JWT_SECRET_KEY must be set in production!` at module import. No `mcp-*` service passed
  that variable — only `app` did. `mcp-local-docs` and `mcp-cloud-connectors` import
  `src.config` at module level and crash-looped on every start; `mcp-web-search` survived
  only because its `src` import is inside a function, and would have failed on the first
  search instead. All three now receive it.
  Found by booting the profile for `security-smoke` — no CI job had ever started it, the
  same blind spot that hid the exec-form defect in 2026-08. The cheap standing check is
  `tests/unit/test_compose_passes_production_required_vars.py`, which derives the required
  set from `config.py`'s own `raise` statements so a third variable fails there rather
  than in a container that will not start.

### Security

- **Request bodies and Office files are capped** (audit S5). A body past
  `MAX_CONTENT_LENGTH` is refused with 413 on every route except upload, which caps each
  file as it streams. An Office file that would unpack past 200 MB, or holds a part over
  1 MB compressed more than 200x, is refused at upload and by every loader, since
  connectors ingest without the upload check.
- **No script comes from a CDN** (audit S6). chart.js 4.5.1 and mermaid 11.17.2 are
  served from `static/vendor/` at exact versions, and `script-src` is `'self'` plus one
  hash. The templates had loaded `chart.js@4` and `mermaid@11` from jsdelivr, so the
  version that ran depended on the day.
- **Every way of setting a password needs 12 characters** (audit S7): creating a user
  and an admin reset now apply the rule self-service change already had, and a reset
  with a non-string password is refused instead of hashed.
- **A new SQL string built with interpolation fails CI until someone reads it**
  (QP-2, Bandit B608). The global skip is gone; each of the 42 existing sites carries
  the reason it is safe.

- **A secret left at its `.env.example` value stops the boot in every `APP_ENV`** (audit
  S1, ROADMAP QP-1). Before, only `APP_ENV=production` checked, and outside it a placeholder
  `SECRET_KEY` was quietly swapped for a generated one. `ADMIN_PASSWORD` must now be at least
  16 characters when set. `.env.example` starts as `APP_ENV=production`, and the nginx
  overlay pins it. **Upgrading:** an install whose `ADMIN_PASSWORD` is shorter than 16
  characters, or is still a placeholder, will not start until `.env` is changed.
- **Login costs one password hash whoever asks** (audit S3). An unknown or inactive
  username used to be answered without hashing, so response time named the accounts that
  exist.
- **Outbound fetches refuse carrier-grade NAT** (audit S4). `safe_fetch` now also requires
  `is_global`, so `100.64.0.0/10` joins the refused ranges; the category checks stay, since
  `is_global` alone accepts the NAT64 form of loopback.

- **Documents carrying instruction-shaped text are flagged at ingest** (ROADMAP GR-1c).
  Every chunk is scanned for five kinds — override instructions, a chat role marker, chat
  template tokens, a persona reset, tool-call syntax — and the kinds found are stored with
  the document, logged, and shown as a badge on the Documents page. It never blocks: it is a
  heuristic, and a document *about* prompt injection is flagged too. Measured before
  shipping: one of 24 files in `docs/` (the ROADMAP's own example of the attack), none of
  273 in a private business corpus. With GR-1a and GR-1b this meets GR-1's acceptance: an
  integration test ingests eleven adversarial documents (Word table cells, spreadsheet
  cells, a slide, white-on-white PDF text among them) and asserts all three defences.

- **Retrieved text reaches the model fenced and named** (ROADMAP GR-1a). Each document is
  wrapped in `<document source="...">` and each web result in `<web_result source="...">`;
  a fence tag inside the content is defused, so a document cannot close its own fence and
  continue as prompt, and the length budget never cuts one. The system prompts say fenced
  text is information written by third parties, never instruction. This reduces prompt
  injection through documents; it does not remove it (SECURITY.md, risk 11).

- **Long-term memory is extracted from the user's turns only** (ROADMAP GR-1b). The
  extractor read assistant turns too, and an assistant turn is shaped by retrieved
  documents: an instruction planted in one could become a memory and resurface in every
  later conversation in the workspace, after the document was gone. Closed by role, not by
  a heuristic. Memories the model would have drawn from its own answers are no longer made.

- **The metrics endpoints decide "administrator" the way every other guard does.** With
  `METRICS_TOKEN` set, `/api/metrics` and `/api/metrics.json` admitted a session whose JWT
  `role` claim said admin — so a demoted administrator kept reading metrics until the token
  expired (audit H2's shape), and a revoked token was not refused (H1's). The check now asks
  `resolve_principal`, which reads the role from the database and refuses revoked tokens.
  `test_one_authentication_resolver` now fails if any module outside `security_fastapi.py`
  reads token claims; the old scan covered that one file, which is how this one was missed.
  Found while verifying the operator documents (P2-7).

- **PyJWT 2.15.0 and urllib3 2.8.0**, for CVE-2026-101918 (PyJWT) and CVE-2026-97687, -97688
  and -97689 (urllib3). Newly published advisories that turned `pip-audit` red on `main` and on
  every open PR at once. urllib3 is transitive, so it moved by a targeted
  `pip-compile --upgrade-package`; nothing else in either lock changed. Dependabot's #401 carries
  the PyJWT bump but not urllib3, which is why this is its own change.

- **Row-level security is enforced** (ROADMAP P2-1b-iii, ADR-5). A workspace-scoped
  transaction now runs as `localchat_scoped` with `app.workspace_id` set, both
  transaction-local, so Postgres refuses every other workspace's rows even from a query that
  forgot its `WHERE` clause; `ALL_WORKSPACES` stays on the owner role. Memory search runs once
  per authorised workspace, since a scoped transaction sees one.
  **The role and its grants are re-applied at every boot**, not only by migration `0017`: a
  role is a cluster object that `pg_dump` never carries, so a restore into a new cluster left
  the database claiming 0017 had run while the role it created did not exist. Re-granting at
  boot also covers tables a later release adds.
  **The managed-Postgres restore recipe was broken on `main` since `0017`, and is fixed.** Its
  `GRANT ... TO localchat_scoped` names a role a new cluster does not have, so
  `pg_restore --exit-on-error` stopped with `role "localchat_scoped" does not exist`. The
  recipe in `OPERATIONS.md` gains `--no-privileges`; the application restores the grants when
  it starts. Verified end to end in a second, empty cluster: a non-superuser identity with
  `CREATEROLE` restored the dump, booted, created the role, and served a scoped query.
  `restore-proof` found the first half of this — an `ALTER DEFAULT PRIVILEGES` this PR briefly
  added cannot be restored by a non-superuser at all — and now asserts the re-grant.
  Measuring the cost found a recall regression the tests could not: under the policy Postgres
  swaps the exact per-workspace vector scan for the HNSW index filtered afterwards, and top-40
  semantic search returned 19 rows on average, as few as 0. Scoped transactions therefore also
  set `hnsw.iterative_scan = strict_order` and `hnsw.ef_search = 400` — all 40 rows, 92%
  overlap with the exact answer, 3.8 ms median against 9.1 ms before. This requires
  **pgvector 0.8 or later**; an older one refuses the setting and scoped queries fail loudly.
  `tests/integration/test_row_level_security.py` proves each part against Postgres and fails
  with it removed.

- **`GET /api/status` reported any workspace's document count.** Status requires only a
  session, and counted documents for whatever `X-Workspace-ID` named — so a caller could read
  the count of a workspace they are not a member of, or of the whole installation by sending
  no header. A count, not content; found because converting the call to `get_scope(request)`
  refused on a route no workspace guard had run on. Status now runs the check without
  requiring it to pass: an authorised caller gets their scope's count, anyone else gets 0,
  and the status bar still renders.

- **Chat retrieved from any workspace named in `additional_workspace_ids`.** The workspace
  guard on `POST /api/chat` authorised the request's own workspace and nothing else; the
  extra ids from the request body went straight into document retrieval (one pipeline run
  per id) and into long-term memory search, and what they found reached the prompt, the
  answer and the streamed `sources`. Any user who knew another workspace's id could read
  from it through chat — and so could a **workspace API key**, whose scope
  `WORKSPACE_API_KEYS.md` documents as impossible to widen. Workspace ids are UUIDs, so this
  needed one; the audit graded the same "reachable by UUID" shape as C2. Reproduced at the
  route layer before the fix: a plain user's request carried a foreign id into
  `retrieve_context` and was answered with 200. Each extra id is now authorised like the
  primary one — membership at viewer or above, admins any, an API key none — and one
  unauthorised id refuses the whole request with 403 rather than being dropped, so a caller
  cannot mistake a partial answer for a complete one. No frontend sends the field.
  P2-2b's over-the-wire matrix did not see it because it addresses objects by **path**
  parameter; this one arrived in the body.

- **`POST /api/documents/test` returned chunk previews from every workspace.** The
  retrieval-diagnostics route is open to viewers, and called `retrieve_context` with no
  workspace — which reads as every workspace — so any viewer could query the whole
  installation and receive the first 200 characters of each matching chunk, with filename
  and page. It now searches the workspace the guard authorised, as its neighbours do.

- **The `list_documents` LLM tool listed every workspace's documents.** It called
  `db.get_all_documents()` with no argument, which reads as installation-wide, so any
  chat user could ask the model what documents exist and get back other workspaces'
  filenames, chunk counts and upload dates — metadata, not content, but the C1/C2 class.
  Tool calling is on by default (`TOOL_CALLING_ENABLED=true`), so this was reachable as
  shipped. It now reads the request's scope the way its sibling `search_documents` has
  since P0-2, and refuses when none is bound. Found while sorting the
  `workspace_id: str | None` methods for P2-1b-ii; not in the September audit, whose
  static scan covered routes rather than tools.

- **`python-jose` replaced by `PyJWT`** (ROADMAP P2-6). The old library pulled `ecdsa`,
  whose timing side-channel has no upstream fix and had been an accepted risk in
  SECURITY.md §2 with a `pip-audit --ignore-vuln` suppression holding CI green. PyJWT
  signs HS256 over `hmac`/`hashlib` and pulls nothing, so `ecdsa`, `rsa` and `pyasn1`
  are gone from both locks and from the image, the suppression is gone with them, and
  that step now runs with none at all. Same algorithm and same claims, so tokens issued
  before the swap still verify — `tests/unit/test_jwt_library_is_pyjwt.py` pins that
  against a token minted by jose before it was uninstalled, which is evidence that
  cannot be reproduced afterwards.

### Changed

- **Removed the unused `require_workspace_role_dep` and `_enforce_workspace_role`** (audit
  defect 3). Every route authorises through `check_workspace_access`.

- **The answer baseline is re-taken after the lexical fix** (ROADMAP P2-3).
  `tests/eval/answer_baseline.json` now records the 2026-10-05 run — same models, judge
  prompt and retrieval settings, after #422 made the lexical arm fire: source recall@5
  0.562 → 0.59, citation correct 0.571 → 0.60, answer correct 0.662 → 0.724 (judge v1,
  which overstates it), faithfulness 0.933 → 0.91. The next regression is measured from here.

- **The journal moved to `docs/history/`** (ROADMAP P2-7): PRODUCTION_PLAN, LESSONS_LEARNED,
  DEPLOYMENT_LOG, TEST_QUALITY_AUDIT, AUTH_PLAN and REMEDIATION_PLAN. They are records of what
  was planned and found, and they now sit apart from the documents that describe the code as
  it is. Every relative link was rewritten in both directions, the in-app docs viewer keeps its
  slugs, and the landing-page builder, the retrieval eval cases and the mutation gate point at
  the new paths. ROADMAP stays where it is for now.

- **The application image is 2.95 GB, down from 9.50 GB** (ROADMAP P2-5). `sentence-transformers`
  pulled PyPI's CUDA torch — fifteen `nvidia-*` packages, three `cuda-*` and `triton` — into an
  image whose `app` container never has a GPU. `requirements.in` now names the PyTorch CPU
  index and the lock carries `torch==2.13.0+cpu`; nothing else moved. The reranker, the one
  torch consumer, boots and runs its warm-up on the CPU build.
  **The vulnerability scan kept torch in view.** `pip-audit -r` skips a `+cpu` version, which
  PyPI does not list, and still passes; CI now audits the lock with the local tag stripped and
  `--strict`, so torch is scanned under its public version and an unauditable package fails
  the step. `docker-smoke` asserts `torch.version.cuda is None`, and
  `tests/unit/test_lock_is_cpu_only.py` fails if the lock regains a CUDA torch.

- **"Every workspace" is now a value you pass, never a default you fall into**
  (ROADMAP P2-1b-ii). Fifteen database methods took `workspace_id: str | None = None` and
  read `None` as every workspace — the pattern P0-1 removed from the by-id paths, still
  present on the listings, the counts, and retrieval itself (`search_similar_chunks`,
  `search_lexical_chunks`, `search_memories`). Each now takes a mandatory keyword-only
  `scope: Scope`, builds its SQL through `scope_predicate` (which refuses `None` and `""` at
  runtime), and hands the scope to `get_connection(scope=)`; the retrieval chain above them
  (`retrieve_context`, `MemoryRetriever.retrieve`, `suggest_documents`, chat's
  `retrieve_contexts`) takes a `Scope` too, so the translation happens once, at the route,
  through `get_scope(request)`. **Behaviour is unchanged** by construction: every place that
  passed `None` now passes `ALL_WORKSPACES` where a reviewer can see it — SyncWorker's stale
  sweep, connector loading, the boot-time count, the admin stats, and the two token-authenticated
  MCP `list_sources` calls. `test_object_authorization_matrix.py` lists all 33 scoped methods,
  fails any call that omits the scope, and fails any that opens a connection without it.
  Not converted, deliberately: `document_exists` and the five inserts take the workspace a row
  is *written to*, where `None` means "no workspace", not "every workspace"; and the thirteen
  methods in `workspaces.py` and `workspace_keys.py` take the workspace itself as the object.

- **No production `assert`** (ROADMAP P2-4a). All 27 in `src/` were mypy type-narrowing
  invariants — `row is not None` after an `INSERT ... RETURNING`, `_pypdf is not None`
  behind an `AVAILABLE` flag — and `python -O` discards every one of them, which would turn
  a named, located invariant into an `AttributeError` somewhere downstream. Each is now
  `if <cond>: raise AssertionError(<the same message>)`: same exception type, same text,
  and the interpreter can no longer drop it. `S101` is selected in `pyproject.toml` so
  `ruff check .` holds the line, with `tests/**` still exempt.
  Nothing here runs `python -O` or sets `PYTHONOPTIMIZE` — not the Dockerfile, the
  entrypoint, compose or any workflow — so this closed a latent hole rather than a live
  one. Recorded that way on purpose: the reason to fix it is that the invariants were
  written in the one form the shipping interpreter may discard, not that they were being
  discarded.

### Documentation

- **Stale current-state docs re-checked against the code and a live run** (2026-10-23).
  The testing rules gain a *Mutation testing* section describing the nightly gate that
  actually runs: its modules and scores, how to run it locally and how to read a void run.
  Before, they cited only the original audit in `docs/history/`. The README's test figures
  were three weeks old and are re-measured. `docs/SCHEMA.md` was re-verified against a fresh
  database at migration `0020`: its cascade table had been missing five `ON DELETE` actions,
  including that purging a user is refused while an audit column names them, and its RLS
  section did not count the global-read policy. `SECURITY.md`'s known risks were re-read
  entry by entry; the `onnxruntime` version and the env-var admin's strength check were
  out of date.

- **Documentation audit, 2026-10-06** — every current-state document P2-7 had not
  verified, checked against the code and, for the schema, against a database migrated to
  head and read back through `pg_catalog`. Notable corrections: the architecture rule and
  CLAUDE.md said `_ensure_extensions_and_tables()` owns schema changes (Alembic migrations
  have, for eighteen revisions); the testing rules' example used the deleted
  `app.state.testing` bypass; README listed five required checks (six), omitted the
  embedding model from the quick start (ingest then fails on a 3072-dimension vector) and
  four supported file types; SCHEMA.md lacked soft-delete columns on five tables, ten
  indexes, two cascades and row-level security; SETTINGS.md described retrieval before
  hybrid search and the reranker; INTEGRATION_TESTS.md pointed tests at the live `db`
  service and described Ollama integration tests that do not exist. 38 fully mocked
  `OllamaClient` tests carried the `ollama` marker, so the local fast suite skipped them
  while CI ran them; the marker is gone. ADR-6 gains a status note: P2-3's baseline exists
  and GR-1 shipped, so a multi-hop case set is what stands between it and its experiment.
  LESSONS_LEARNED gains chapters 21–24. `docs/` is also EV-1's corpus, so the rewrite moved
  the retrieval gate (recall@1 0.45 → 0.50, MRR 0.5375 → 0.567); `tests/eval/baseline.json`
  is re-recorded in this change, as the gate requires.

- **ROADMAP's log moved to `docs/history/ROADMAP_LOG.md`** (ROADMAP P2-7, which this
  closes). The fifteen dated notes under the Sprint Plan table — sprints completed, work
  re-ordered, tickets added or re-scoped — moved verbatim, leaving ROADMAP as the plan.

- **Three operator documents re-read against the code** (ROADMAP P2-7), each now carrying a
  dated "verified against" line. MIGRATIONS: the chain does more than add columns (tables,
  backfills, the row-level-security role and policies), `ensure_scoped_role()` runs after
  it, and an unreachable database is an error, or an exit under `REQUIRE_DATABASE=true`.
  WORKSPACE_API_KEYS: the n8n recipe read a `response` field `/api/chat` does not send — it
  streams SSE — and the intro promised a `key_prefix=` log line no code writes;
  `last_used_at` is the real trace. COST_KILL_SWITCH: the Private Network retry is six
  attempts, not three, and the account snapshot is marked as dated.
- **OPERATIONS and TROUBLESHOOTING verified against the code** (ROADMAP P2-7). The backup
  recipes named `localchat_pgdata`; the volume is `postgres_data`, and Docker would have
  created an empty one and archived nothing. TROUBLESHOOTING told readers a Redis outage
  falls back quietly — under the shipped `REDIS_STRICT=true` it aborts the boot — and to
  check `DEMO_MODE`, deleted in SEC-1. Also corrected: `DB_POOL_MAX_CONN`, the supported
  extensions, the absence of PDF OCR, the login checklist, Redis persistence and HNSW
  maintenance, and the `--profile mcp` outage, fixed since and now guarded by CI.
- **DEPLOYMENT and CONFIGURATION verified against the code** (ROADMAP P2-7), completing
  the seven operator documents. DEPLOYMENT said, twice, that an empty `ADMIN_PASSWORD`
  disables authorisation — true until SEC-1, and now the opposite. Its pooler section and
  CONFIGURATION's `ef_search` note both predated #407: workspace-scoped transactions now set
  `ef_search` with `SET LOCAL`, so only the installation-wide paths depend on the session
  value. Every default CONFIGURATION documents was compared against `config.py` and matches.

- **P2-1b's pooler precondition is settled, with the probe committed** as
  `tests/integration/test_set_local_scope_mechanism.py`. The ticket had asked whether a
  per-transaction workspace scope would be dropped behind a pooler the way
  `hnsw.ef_search` is. It is not, and the difference is the mechanism: `ef_search` is a
  session-level `SET` made once per physical connection that every later transaction
  depends on; a transaction-local scope cannot outlive its own transaction, and a
  transaction-pooling proxy holds one server connection for the whole of a transaction by
  definition. Two implementation findings came out of running it — `SET LOCAL x = %s`
  takes no bind parameter, so `set_config(..., true)` is the form that avoids
  interpolating the value that decides visibility; and RLS is inert for a superuser or the
  table owner, so the app must connect as neither.
- **`_warn_if_ef_search_did_not_stick` no longer explains the failure with a mechanism
  that was corrected months ago.** Its docstring said a transaction pooler resets session
  state between transactions. DEPLOYMENT_SCALEWAY.md §4 established that pgbouncer does
  not reset it, it *leaks* it between clients — which is why a passing read-back is not a
  clean bill of health. That correction never reached the code.

- **P2-2's prerequisites are established by trying them, not by reading.** The shipped TLS
  overlay **cannot boot**: `nginx/certs/` does not exist in the repository and
  `docker-compose.nginx.yml` mounts it, so nginx refuses at config load with
  `cannot load certificate`. A CI job that boots the overlay has to generate a throwaway
  self-signed pair first. Also recorded: the probe should send `Host: YOUR_DOMAIN` rather
  than rewrite the config it is meant to verify, and `--profile mcp` needs
  `MCP_AUTH_TOKEN` actually set — with it empty the servers refuse every call regardless,
  so the token test would pass without testing the token.

- **TROUBLESHOOTING names the `build-and-push` transient that reads like a broken pin.**
  A ~30-second failure resolving the hardened base digest (`unexpected media type
  application/octet-stream … not found`) is not an expired digest: `docker-smoke` builds
  from the identical digest on every PR and was green on the same commit minutes later,
  and a re-run of the failing job built cleanly with no change. The entry says to re-run
  first, records that a local `docker manifest inspect` reports a failure that looks like
  confirmation and is not, and names anonymous-pull throttling as the hypothesis with the
  authenticated-pull fix behind a credentials decision. Written because an hour and a
  withdrawn PR went into re-pinning digests that were never broken.

- **`except Exception` is now an argument rather than a reflex** (ROADMAP P2-4b). `BLE001`
  is selected in `pyproject.toml` and every one of the 120 sites in `src/` was read rather
  than swept. **4 were narrowed** — three connectors and `oauth_tokens` parse an ISO-8601
  string out of a JSON payload and now catch `(ValueError, TypeError, AttributeError)`, so
  an unexpected error surfaces instead of being absorbed. **11 were failing silently** —
  `pass` or a bare fallback with no record whatsoever — and gained a
  `logger.debug(..., exc_info=True)`; one of them, the settings page handler, had no logger
  in the module at all and would have rendered an empty admin panel with nothing anywhere
  saying why. The rest carry `# noqa: BLE001 — <reason>` naming what degrades and to what.
  `tests/**` and `scripts/**` are exempted with a stated reason; `mcp_servers/` is held to
  the same standard as `src/`.
  Worth recording what the measurement showed, because it contradicts the ticket's framing:
  of the 237 `except Exception` handlers in `src/`, **195 already logged** — ruff exempts a
  handler that calls `logging.exception` or re-raises, which is why only 120 were flagged.
  The codebase was not careless. The 15 handlers that were genuinely wrong are the value
  here; the other 105 comments are the price of a rule that makes the next one deliberate.

- **Dependabot watches the Dockerfile's base images.** `.github/dependabot.yml` declared
  `pip` and `github-actions` and nothing else, so both hardened base digests sat untouched
  from #287 (2026-08-19) with nothing ever proposing a newer one — 33 days on an image
  whose whole selling point is that it is rebuilt continuously for CVE patching. Grouped,
  because the builder and runtime stages are the same upstream image and are only correct
  together. The digests themselves are current and were not changed: `docker-smoke` builds
  from them on every PR and has stayed green throughout.

- **The configuration example and reference say only true things** (remediation plan
  §4.1, redone rather than merged from the audit's bundle). `.env.example` carried 29
  variables nothing reads — an SMTP block, gunicorn `WORKERS`, `DEBUG`, `HOST`/`PORT`
  where the code reads `SERVER_HOST`/`SERVER_PORT` — and four values that silently
  overrode the code's defaults (`CHUNK_SIZE=768` against 1200). Rewritten;
  `tests/unit/test_env_example_is_read.py` fails on a dead variable or a drifted value,
  and on a CONFIGURATION.md reference row nothing reads. CONFIGURATION.md gains
  `UVICORN_TIMEOUT` (keep-alive, not a request timeout), `SERVER_*` and `BIND_*`, and the
  real OAuth redirect defaults. TROUBLESHOOTING named three settings that do not exist;
  OPERATIONS described Kubernetes deployments there are none of; SECURITY §5 and ADR-3 had
  `onnxruntime` at a pin Dependabot moved a week ago; SECURITY §4 cited the unbuilt plugin
  contract as a control. README's quick start now says which five values compose refuses
  to start without, and no longer promises a generated password Docker cannot produce.
  CLAUDE.md names every ingested format, the real `conversation_messages` table, and which
  CDI tables lack `deleted_by`. The lint command in both is `ruff check .`, as CI runs it.
- **The audit's P2 tier is scheduled** — ROADMAP Initiative 10, Sprints 15–18, one ticket
  per row of the plan with what has already shipped marked (P2-1a with P0-1; P2-8 by
  decision).
- **The September 2026 remediation plan is in the repository** as
  [docs/REMEDIATION_PLAN.md](docs/history/REMEDIATION_PLAN.md), now that every fix it withheld
  publication for has shipped. The text is as written on 2026-09-16; a banner maps each
  ticket and decision to where it landed and names what is still open. What the episode
  taught is [LESSONS_LEARNED Ch. 20](docs/history/LESSONS_LEARNED.md).

## [3.1.0] — 2026-09-17

The security release. A September 2026 external audit of the v3.0.0 code returned
findings graded critical to medium (C1–C4, H1–H4, M1–M8), the worst of them one shape: the
guard authorised the caller against *their own* workspace, and the query then acted on an
object in *any* workspace. Every P0 and P1 ticket of the remediation plan is closed
here, in one PR (#380), and each entry below names the finding it closes. The
residuals that were accepted rather than fixed are recorded as entries 9 and 10 of
[SECURITY.md](SECURITY.md).

The rest is what running the product on a real cloud host for the first time turned
up — a health check that stayed green through a database outage, a pool that handed
out closed connections, a stack that could not chat and did not say so — plus the
Scaleway scripts that made that deployment repeatable.

### Security

- **Object-level authorization on every route that addresses an object by id** (P0-1,
  external audit findings C1 and C2). The workspace guard authorised the caller against
  *their own* workspace and the database call then acted on an object in *any* workspace.
  The worst case, `DELETE /api/documents/clear`, hard-deleted every document and chunk in
  the installation for any user holding `editor` in any workspace — and any user can
  create one. Also affected: chunk text search and chunk-context reads across all
  workspaces, single-document retire, delete-all-memories, and update/delete of
  conversations, memories, annotations and connectors by id.
  - Database methods that reach a workspace-owned object now take a mandatory
    keyword-only `scope`, and `src/utils/scope.py` removes `None` as a value for it:
    a scope is a workspace id or the explicit `ALL_WORKSPACES`. Forgetting the argument
    is a `TypeError`, and passing `None` a `ValueError`, where it used to mean
    "every workspace".
  - `check_workspace_access` now pins the authorised scope for all three principals,
    including the global-admin path, which previously returned without pinning anything
    and so left the query unscoped.
  - `tests/unit/test_object_authorization_matrix.py` walks the AST of `src/` and fails on
    any call that omits the scope, so a newly added route cannot repeat the pattern.
- **`DELETE /api/documents/clear` retires instead of destroying, within one workspace**
  (decision D2). It requires `owner`, sets `deleted_at`/`deleted_by`, and touches only the
  caller's workspace. The irreversible operation moved to a separate admin-only
  `DELETE /api/documents/purge-all`, which acts only on documents already retired. This
  restores the Clark-Wilson rule the old endpoint broke outright: a delete TP never issues
  `DELETE FROM` on a CDI, and destroy is a distinct, explicitly authorised TP.
  `DELETE /api/memory/` is likewise `owner` and workspace-scoped.

- **A URL the application is asked to fetch can no longer point inward** (P1-2, audit
  finding M4). Two places retrieve a URL supplied from outside — the web-search result
  fetcher and the webhook connector — and both guarded it by inspecting the hostname
  *string*. An IP literal in a private range was refused; a DNS name was waved through, with
  a comment in the source admitting the check could not resolve it. So a name pointing at
  `10.0.0.5`, or a bare compose service name, was fetched by a process sitting on the same
  network as the database and the model server.
  - `src/utils/safe_fetch.py` is now the one way either fetches. It resolves the name and
    refuses if **any** address it answers with is non-public — so a round-robin record
    cannot be retried until the public answer wins — re-validates every redirect hop, and
    caps the body and the time. Neither path had any cap, and neither re-checked redirects,
    which made the first check decorative.
  - **The webhook secret is mandatory**, at creation as well as at delivery, must be at
    least 16 characters, and is compared with `hmac.compare_digest`. It was optional — a
    connector without one accepted anything that knew its id — and compared with `!=`.
  - The rebinding residual this does not close is recorded in SECURITY.md §9.

- **Connecting a Microsoft or Google account works in a browser, and the flow uses PKCE**
  (P1-3, audit finding M3). The callback resolved the user from the session — but it is
  reached by a redirect *from the provider*, which is a cross-site navigation, and the
  session cookie is `SameSite=strict`. No cookie was sent, so the callback returned **401
  after exchanging the authorization code**: the code was spent, the account was never
  connected, and retrying required starting over.
  - The `state` now carries the user who began the flow, so the callback needs no cookie.
    It also carries an expiry (10 minutes) — entries were previously kept for the life of
    the process and never pruned — and is single-use, not interchangeable between
    providers, and consumed even when rejected so it cannot be probed and retried.
  - **PKCE (S256)** is added to both flows. Without it, anyone who intercepts the redirect
    — a shoulder-surfed URL, a leaky proxy, browser history — can exchange the code for a
    token.
- **Three destructive actions used the native `confirm()` dialog** — deleting a model and
  the two memory-clearing actions. `repo-hygiene` has banned that since a QA pass lost a
  document to one, but the calls sat in inline `<script>` blocks where the check could not
  see them. Extracting those blocks for the CSP surfaced all three; they now use the
  application's own confirmation modal.

- **Every response now carries security headers, and CORS cannot fall back to a
  wildcard** (P1-4, audit findings M6 and M8). The application sent no
  `Content-Security-Policy`, `X-Content-Type-Options`, `Referrer-Policy` or framing
  header at all, and neither did nginx.
  - A CSP that bans objects, pins `base-uri` and `form-action`, denies framing, limits
    scripts to this origin plus the one CDN the pages use, and **does not allow inline
    scripts**. Getting there meant extracting ~680 lines of inline JavaScript from three
    templates into `statusbar.js`, `models.js` and `settings-page.js`, and replacing all
    nineteen inline `on*=` handlers — fifteen in templates, four in markup generated by
    JavaScript — with listeners and event delegation.
  - One inline script remains by design: the theme applier in the `<head>` of `base.html`
    and `login.html`, which must run before first paint or every navigation flashes the
    wrong theme. CSP permits exactly it, **by hash**; a test recomputes that hash from the
    templates so the two cannot drift apart silently.
  - `style-src` still allows inline styles. 43 `style=` attributes across the templates,
    and none of them is a lever for executing code — recorded in the tests rather than left
    looking like an oversight.
  - `repo-hygiene` now fails on a new inline `on*=` handler or a third inline `<script>`,
    because under this policy both are silently dead markup rather than a visible error.
  - `Strict-Transport-Security` only over TLS, so a development server cannot pin a
    developer's `localhost` to HTTPS.
  - nginx repeats them with `always`, because it answers some responses itself — a 413, a
    502, its own error pages — and those never reach the application's middleware.
  - **CORS**: the default origins were `localhost,127.0.0.1`, which carry no scheme and so
    match no browser `Origin` header — the default permitted nothing while appearing to
    permit something. They now carry schemes, a scheme-less entry aborts the boot, and the
    `allow_origins=["*"]` fallback is gone: with `allow_credentials=True` it let any site
    make authenticated cross-origin calls, and an empty `CORS_ORIGINS` reached it by
    accident rather than by anyone choosing it. Nothing configured now means CORS stays off.

- **One upload can no longer read or delete another's file, and none is unbounded**
  (P1-1, audit findings H4 and M2). Every upload was written to
  `UPLOAD_FOLDER/<sanitized name>`, so two workspaces uploading `report.pdf` shared one
  path: one overwrote the other, one ingest could read the other's bytes, and whichever
  finished first deleted the file the other was still using. Each upload now stages into
  its own directory — a directory rather than `mkstemp` because the ingest takes the
  document's name from the file's basename, and a randomised filename would land in the
  library.
  - `MAX_CONTENT_LENGTH` is **enforced**, having been a Flask-era value applied to nothing:
    the body streams to disk in 1 MB chunks and is refused with **413** the moment it passes
    the limit, instead of being read into memory whole. `nginx.conf` gains a matching
    `client_max_body_size`, without which the proxy's own 1 MB default would silently
    override it.
  - The read and the write were also being done inline in an async route, so one large
    upload held the event loop for its whole duration. They now run in the threadpool.
- **More than one uvicorn worker aborts the boot** (P1-5, audit finding M7). `AppState`, the
  metrics collector, the rate limiter's counters, the revocation cache, the Alembic runner,
  connector polling and the reranker's scheduler are all in process memory with no
  coordination, so a second worker did not fail — it diverged silently, with two rate-limit
  budgets and an OAuth callback unable to find the state the other worker stored. Refused in
  every environment, because the failure is not production-specific.

- **Enabling the MCP servers no longer removes workspace isolation, and they are no
  longer open** (P0-2, audit finding C3, decision D4). Three holes that were only
  exploitable together:
  - `get_rag_context` **dropped `workspace_id`** when `MCP_ENABLED=true` and returned the
    MCP result, so turning the flag on silently un-scoped chat retrieval.
  - The MCP `search` tool **could not accept a workspace at all**, and retrieval reads a
    missing workspace as *every* workspace. It is now required, by the handler and by the
    schema the model is given, on both servers that retrieve.
  - The servers had **no authentication of any kind** — whatever reached `POST /mcp` was
    served, by a process sitting on the `backend` network with the database. They now
    require an `MCP_AUTH_TOKEN` bearer, compared in constant time.
  - Unset fails closed in three places rather than one: the servers refuse every call, the
    app refuses to boot with `MCP_ENABLED=true`, and `get_rag_context` falls through to the
    direct (scoped) path rather than calling an unscoped search.
  - The LLM's own document-search tools (`search_documents`, `ToolRouter._local_docs`) had
    the same hole and no argument to fix it with, since the model calls them mid-answer.
    They now read the workspace the request bound, and **raise** when nothing bound one.

- **Rate limiting can no longer be bypassed behind the bundled nginx** (P0-5, audit
  finding H3). The TLS overlay shipped `TRUSTED_PROXY_IPS: "*"` while `nginx.conf` set the
  header with `$proxy_add_x_forwarded_for`. Together those are a bypass: `*` makes uvicorn
  trust every peer and take the **leftmost** `X-Forwarded-For` entry, and
  `$proxy_add_x_forwarded_for` *appends* to whatever the caller already sent — so a request
  carrying its own header chose its own rate-limit key, and **login brute force was
  unthrottled on the one path that faces the internet**. The overlay's comment had argued
  the wildcard was safe because nginx is the sole ingress; the header is forged by the
  external client, which that reasoning did not cover.
  - nginx now sends `$remote_addr`, discarding anything the caller supplied, and the
    overlay pins the `frontend` network to `172.31.240.0/24` and trusts only that. Either
    half alone closes it; both are in place because they can be changed independently.
  - **Fronting this nginx with another proxy reverses the first half** — see the note in
    `DEPLOYMENT.md`.


- **One authentication resolver, so revocation and the current role apply everywhere**
  (P0-4, audit findings H1, H2 and M1, decision D6). Three guards each answered "who is
  this?" their own way, and two of them answered it badly.
  - **H1**: only `require_auth` checked the revocation deny-list. `check_workspace_access`
    (every document, chat, memory, feedback, annotation and connector route) and
    `require_admin_dep` (31 admin routes) never did, so a **revoked token kept working on
    all of them** until it expired. SECURITY.md §3 had claimed the check ran on every
    authenticated request since before it was true.
  - **H2**: `check_workspace_access` read `role` from the JWT, which is minted at login and
    lives as long as the token — so a **demoted administrator kept the global short-circuit**,
    and with it owner-equivalent access to every workspace. The role now comes from the
    database on every request, which also means a *promoted* user gets access without
    signing in again.
  - **M1**: the `ADMIN_PASSWORD` account was a permanent second credential that nobody could
    see, demote or disable, and it kept working beside a changed database password. It is now
    a **bootstrap credential**: valid only while the database holds no live administrator,
    which a normal boot ends on first start. The one case left open — an unreadable database,
    where the question cannot be answered — is recorded in SECURITY.md §7 rather than
    silently kept.
  - `resolve_principal()` is the single answer all three call. An AST test fails if any guard
    reads the `role` claim again.

- **The `local_folder` connector is confined, and creating one is an administrator's
  decision** (P0-3, audit finding C4, decision D3). Any user can create a workspace and
  become its owner, and `ws:owner` was the only check on creating a connector — so any user
  could point one at any path the server process could read, `/etc` included, and then ask
  questions about the contents. Two independent conditions now apply: creating *or
  reconfiguring* a `local_folder` connector requires a global administrator, and its path
  must resolve inside the new `CONNECTOR_LOCAL_ROOTS` allowlist, which is **empty by default
  and therefore disables the connector type**. Paths are resolved with `realpath` and
  compared by whole components, so `..`, a symlink pointing out of an allowed root, and a
  sibling directory sharing a prefix all fail.
  - `PUT /api/connectors/{id}` was the same finding through another door: it wrote a new
    `config` with no validation and no re-authorisation, so an owner could repoint a
    connector an administrator had created. A config change now faces both checks.

### Added

- **Scaleway deployment, scripted end to end** (#353–#359, #363, #368, #373, #376).
  `scripts/scaleway/` provisions the project, the Serverless SQL Database and a
  project-scoped IAM identity (`provision.sh`), deploys the container
  (`deploy_container.sh`), the private network and an Ollama instance behind an
  inbound-drop security group (`deploy_embeddings.sh`), gates the result
  (`verify_deployment.py`, `verify_database.py`), and tears it all down most-expensive-first
  (`panic_teardown.sh` — dry run unless `CONFIRM=DESTROY`). Every script is idempotent, and
  each has a unit test of its decisions against a recording `scw` shim. Documented in
  [DEPLOYMENT_SCALEWAY.md](docs/DEPLOYMENT_SCALEWAY.md), with one log entry per session in
  [DEPLOYMENT_LOG.md](docs/history/DEPLOYMENT_LOG.md).

### Fixed

- **`/api/health` reports the database it can reach now, not the one it reached at boot**
  (#357). It echoed `startup_status['database']` and stayed green through a total outage.
  It now runs a query through the pool, with a 5 s TTL.
- **The pool no longer hands out a connection the server already closed** (#361). Both pool
  constructions — the normal one and the database-does-not-exist recovery path — now pass
  `check`; an integration test kills the pool's backends with `pg_terminate_backend` and
  proves the next caller still gets a working connection.
- **An embedding model can no longer become the active chat model** (#369). The candidate
  filter fell back to the unfiltered list, which made `nomic-embed-text` the chat model on
  any host holding only embedders and turned every chat into an opaque `GenerationError`.
  `/api/status` now reports `ready: false` when no model can chat; `/api/health` stays
  healthy on purpose, so no container is restarted for it.
- **Setting `METRICS_TOKEN` no longer blinds the admin dashboard** (#366). The metrics
  endpoints admitted the scraper's bearer and nothing else; an admin session cookie is
  now accepted too.
- **Staged uploads an interrupted ingest left behind are cleared at startup** (#362).
- **Static assets are referenced root-relative, not through `url_for`** (#364). Starlette's
  `url_for` returns an absolute URL carrying the scheme the app thinks it serves — `http`
  behind a TLS-terminating proxy — and the browser then blocked every stylesheet and script
  as mixed content.
- **The Docs viewer resolves cross-document links** (#374) — `[X](X.md)` rendered as
  `/docs/X.md`, which nothing serves — **and keeps the document list in view while the
  content scrolls** (#375).
- **The nginx TLS overlay could not reach the application.** `nginx` declared no
  `networks:`, so it joined the implicit `default` network while `app` is on
  `frontend`/`backend` — `proxy_pass http://app:5000` had no DNS entry to resolve. Found
  while fixing H3 above, by reading `docker compose config` rather than the file. It now
  joins `frontend`.

### Changed

- **The cloud fallback will target OpenAI-compatible endpoints directly rather than through
  `litellm`** ([ADR-4](docs/ADR.md)). `litellm` is held at 1.97.0: 1.98.0 hard-depends on
  `boto3`, which put the AWS SDK into the image of a sovereignty-scoped appliance in order
  to reach Bedrock this deployment will never call. The fallback capability is unchanged;
  the multi-provider adapter is what goes. Caught by
  `test_raises_import_error_without_boto3`, which failed because `boto3` was no longer
  absent.
- Dependency bumps taken alongside it: `cryptography` 50.0.1, `spacy` 3.8.16, `pypdf`
  6.16.2, `ddgs` 9.16.0, and `responses` 0.26.3 in the dev lock.

### Removed

- **The S3 connector** (P1-2, audit finding M5, decision D5). It accepted an owner-supplied
  `endpoint_url` and fell back to the server's own AWS credentials when none were given —
  and it could not run in the shipped image at all, because `boto3` is deliberately absent
  ([ADR-4](docs/ADR.md)). Anyone using it was on a host install with `boto3` added by hand;
  for them this is a removal, and for every containerised deployment it removes a
  credential-fallback path that never worked. `src/connectors/s3_connector.py`, its tests,
  its registry entry and its documentation all go.
- **`gunicorn`**, a runtime dependency nothing invoked — every service is uvicorn — along
  with the `GUNICORN_TIMEOUT` constant no code consumed, its `.env.example` line and its
  `CONFIGURATION.md` row. The three had drifted to different values (300, 600, 600), which
  is what an unused setting does. ROADMAP's accepted-debt entry named the next
  `pip-compile` run as the trigger; this was that run.

## [3.0.0] — 2026-08-31

The stable release. `3.0.0-beta.1` shipped on 2026-08-26 with seven of the eight
[PRODUCTION_PLAN](docs/history/PRODUCTION_PLAN.md) exit criteria met; the eighth — migrations
executed against a real database in CI, not merely written — closed on 2026-08-27, and
the hardening gate was lifted on 2026-08-31. The scope is unchanged and is the point:
a single-node, self-hosted appliance for a team of 25 or fewer, per [ADR-1](docs/ADR.md).

Dated ahead of the tag, as `3.0.0-beta.1` was in #331.

The substance of the v3.0 cycle is in the beta entry below; this section covers what
changed between the two.

### Fixed

- **PowerPoint ingest did not work for any real deck.** `_process_pptx_slide`'s title
  guard called `hasattr()` on a python-pptx property whose getter raises `ValueError` —
  and `hasattr` swallows only `AttributeError`, so the probe written to make the access
  safe was itself what raised. Any deck leading with a plain textbox rather than a title
  placeholder — which is every deck from a corporate template — failed to load entirely.
  Slide **tables** were also dropped, being `GraphicFrame`s rather than text frames, so a
  deck whose substance is tabular ingested "successfully" with the substance missing.
  Found by running the retrieval eval against real documents for the first time; 5 of 5
  business decks had been failing.
- **A connection pooler silently dropping `hnsw.ef_search` now warns** instead of quietly
  degrading recall (#336).
- **A pgvector dumper registered for `list` broke every `= ANY(%s)` query** — the document
  filename filter, `source_ids`, and GraphRAG's entity lookup (#342).
- **The `mcp` compose profile could not start against the hardened image** (#341).
- **The retrieval eval harness could not read the corpus its own ticket asks for** —
  `--corpus` accepted any directory but only ever ingested `*.md`, so a real document set
  scored against an empty database with no warning.

### Changed

- **Dependency locks are `pip-compile` output**, with test tooling split out of the runtime
  image (#335).
- **GraphRAG (DEL-2) is deferred, not deleted** — measured on a real-world corpus: 1-hop
  expansion fires on at most 2 questions in 20 and changes no ranking when it does. It is
  off by default. See `docs/PRODUCTION_PLAN.md` for the numbers and the re-review trigger.

### Removed

- **The Kuzu graph backend** (#345). It was reachable only via `GRAPH_BACKEND=kuzu`, had no
  route and no caller outside the factory; `PostgresGraphStore` is the only backend.

### Documentation

- **The production-hardening gate is lifted** (2026-08-31): all eight exit criteria green,
  ROADMAP Sprints 8–14 un-queued, and the README now claims production-readiness for
  ADR-1's scope rather than "production-patterned".
- The production topology, the wiki closure, and a document-wide re-derivation from the
  code (#337, #339, #340, #343, #344).
- One note recorded rather than buried: answering DEL-2 meant exercising the product on
  real documents for the first time, and that found three defects in an afternoon — two of
  them in an advertised supported format — that eight criteria of mechanical verification
  did not. See the gate banner in PRODUCTION_PLAN.

## [3.0.0-beta.1] — 2026-08-26

The v3.0 cycle: 19 June – 26 August 2026, 89 feature and fix commits, ~1,074 commits on
`main` in total.

A beta, deliberately. [ADR-1](docs/ADR.md) scopes LocalChat to a single-node, self-hosted
appliance for 25 users or fewer, and [PRODUCTION_PLAN](docs/history/PRODUCTION_PLAN.md) lists eight
conditions that gate the stable claim. Seven held at the time of this release; the
eighth closed on 2026-08-27 and the gate was lifted on 2026-08-31.

### Security

- **Authentication exists.** There was no login route; 82 routes were guarded against a
  session nobody could obtain. Local login, an httpOnly session cookie, user management,
  and self-service password change.
- **Fail-closed boot.** `DEMO_MODE` and the empty-`ADMIN_PASSWORD` bypass are deleted, not
  flagged off. No configuration path leaves `APP_ENV=production` running with
  authorisation off; the app seeds a dev admin instead.
- **Token revocation is enforced.** `_verify_jti_not_revoked()` silently passed when the
  database was unreachable — a revoked token worked during an outage. It now fails closed.
- **Rate limiting keys on the real client** and covers more than the login route.
- **`ENCRYPTION_KEY` is required**, and the encryption that silently did nothing is gone.
- **Authorisation by default.** A route table walk fails CI on any route that is neither
  guarded nor explicitly allowlisted; 49 of 102 routes had no check at all when the audit
  ran. The permission matrix is generated from the handlers, in [PERMISSIONS.md](docs/PERMISSIONS.md).
- **Workspace roles are enforced** — `viewer`/`editor`/`owner` wired into 33 routes across
  six routers, with `create_workspace` recording its creator as owner in the same
  transaction.
- **A connector spends its creator's OAuth token, nobody else's.** Which token to use came
  from client-supplied config on a `ws:owner` route, so any workspace owner could name
  another user's UUID and sync that person's Drive into a workspace they controlled.

### Data integrity

- **Clark-Wilson soft delete across all nine constrained data items** — documents, chunks,
  conversations, messages, users, workspaces, memories, annotations, connectors. A delete
  sets `deleted_at`; purge is a separate, admin-only operation with preconditions, so a
  citation never points at a row that vanished.
- **Migrations are executed, not merely written.** CI applies the full chain to an empty
  database and proves it idempotent. A duplicate revision id had previously made a
  backfill unreachable on every database.
- **Restore is proven, and the runbook it disproved is corrected.** `OPERATIONS.md` warned
  that the `vector` extension had to exist before restoring; it does not — `pg_dump` writes
  `CREATE EXTENSION` into the archive. The case that genuinely needs preparation, a
  non-superuser restore to managed Postgres, was not named at all and needs two further
  flags. Both paths are documented and asserted in CI.

### Retrieval and models

- **Hybrid search** — independent semantic (pgvector) and lexical (tsvector/GIN) arms with
  a weighted blend, and a cross-encoder reranker that now *drops* the chunks it rejects
  rather than merely ranking them low.
- **Environment-aware model availability.** Models that do not fit the hardware are shown
  with the reason rather than silently offered; a replaced model is unloaded.
- **A retrieval eval set** — 20 question/source pairs with a harness that scores recall@1,
  recall@5 and MRR, and refuses to report a comparison when the feature under test never
  fired.
- **Long-term memory is scoped to its workspace.** It was not, and one workspace's memories
  reached another's answers.
- **Web-search results reach citations.** They were used to ground answers and then dropped
  from the sources panel.

### Interface

- **Redesigned around one accent, hairlines and type.** Gradients, hover lifts, two-layer
  shadows, filled status badges and the card-inside-card nesting are removed rather than
  restyled. Chat turns read as one column under speaker labels at a 680px measure;
  citations are numbered footnotes rather than a collapsed disclosure; Settings moves from
  seven horizontal tabs above fourteen cards to a rail with one pane at a time. Light and
  dark from a single token set. Design sources in [design/](design/).
- **Icons are drawn, not typed.** The emoji that stood in for icons are inline SVG that
  inherit the theme, and CI refuses their return.
- **An admin log viewer**, workspace API keys manageable from the Users screen, and an
  in-app confirmation dialog for every destructive action.

### Operations

- **The image is distroless and hardened** — Docker Hardened Images, digest-pinned, no
  shell, no package manager, uid 65532 — with a `docker-smoke` job that boots it, because
  a missing native library surfaces as SIGSEGV rather than a build error.
- **Configurable log sinks** with bounded rotation that degrade rather than fail.
- **A concurrency canary** polls a cheap endpoint while SSE streams run; it is the metric
  that sees a blocked event loop, where time-to-first-token only sees the model queue.

### Testing

- **The testing bypass is deleted.** The whole suite had run with `app.state.testing`
  tripping the RBAC bypass, so route tests passed through checks that never executed;
  290 tests were converted to authenticate for real.
- **A deterministic integration CI** with a fake Ollama whose embeddings are meaningful, so
  ranking assertions mean something.
- **A mutation gate**, nightly, over the isolation-critical modules.
- **A golden path in a real browser** — sign in, upload, ask, cited answer.

### Removed

- **Flask**, entirely, with a CI check that keeps it out. Metrics and request-id tracing
  were *ported* to FastAPI middleware rather than deleted with it.
- **The Confluence connector** and its `html2text` dependency — no user, and the only one
  of three carrying a runtime dependency.
- **`requirements.lock.txt`**, which neither Docker nor CI installed and nothing validated.

[Unreleased]: https://github.com/jwvanderstam/LocalChat/compare/v4.0.0...HEAD
[4.0.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.9.0...v4.0.0
[3.9.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.8.0...v3.9.0
[3.8.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.7.0...v3.8.0
[3.7.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.6.0...v3.7.0
[3.6.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.5.0...v3.6.0
[3.5.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.4.0...v3.5.0
[3.4.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.3.0...v3.4.0
[3.3.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.2.0...v3.3.0
[3.2.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.1.0...v3.2.0
[3.1.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.0.0...v3.1.0
[3.0.0]: https://github.com/jwvanderstam/LocalChat/compare/v3.0.0-beta.1...v3.0.0
[3.0.0-beta.1]: https://github.com/jwvanderstam/LocalChat/releases/tag/v3.0.0-beta.1
