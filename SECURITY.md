# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in LocalChat, please report it privately rather than opening a public issue.

- **Preferred**: GitHub's private reporting, at
  [Security → Report a vulnerability](https://github.com/jwvanderstam/LocalChat/security/advisories/new).
- **Or by email**: jw.vander.stam@gmail.com
- Include a description of the issue, steps to reproduce, and the affected commit/version.
- Every running instance names these channels at `/.well-known/security.txt` (RFC 9116).
- Only the latest release and `main` are supported; there are no maintained release
  branches. A fix for a security advisory ships as a patch release within 7 days of the
  fix merging (see [CONTRIBUTING.md](CONTRIBUTING.md#releases)).

## Known & Accepted Risks

The items below are known, deliberately **not remediated via the usual route** (credential rotation / git history rewrite), and are documented here so a reviewer can establish their status from the repo alone. Reviewed as of 2026-10-23 — re-check every entry against the source when editing this file, and move this date. An entry that is merely old reads exactly like one that is still true.

### 1. Historical leaked local-dev database credential

- **What**: A PostgreSQL password (`PG_PASSWORD`) was committed in plaintext starting with the initial commit (`5499093`) and several early commits — confirmed via `git log --all -S <value>` using the value currently set for `PG_PASSWORD` in the local, untracked `.env` file used for Docker Compose development (intentionally not repeated here — this file is tracked and published, and doing so would make the value more discoverable than it already is, for no verification benefit).
- **Scope**: Used only by the local Docker Compose `db` (PostgreSQL) service for local development (see `docker-compose.yml`). Never used in any deployed/production environment, and never reused for any other account or system.
- **Decision — not rotated, not rewritten out of git history**:
  - *Not rotated*: it only ever protected a local, loopback-bound Postgres instance with no externally reachable production data — rotation provides negligible security benefit.
  - *Not rewritten out of history*: rewriting history (`git filter-repo` / BFG) breaks every clone, fork, and commit reference for a credential that carries no real-world risk once its exposure is accepted. Disproportionate for this case.
  - The credential is treated as **burned**: it must never be reused for any new secret, account, or environment.
- **Compensating controls already in place**:
  - `.env` is git-ignored — the live value is not re-committed by normal use; `.env.example` only ships a placeholder (`PG_PASSWORD=your-password-here`).
  - `src/config.py` fails closed at startup if `PG_PASSWORD` is unset (`raise ValueError("PG_PASSWORD must be set in .env file!")`) — the app can never silently fall back to a default.
  - `docker-compose.yml`'s `db` service publishes port 5432 as `"${BIND_HOST:-127.0.0.1}:5432:5432"`, so by default Postgres is bound to localhost only and is **not reachable from outside the host**, even on a machine with a public IP and no firewall — matching the pattern already used by the `app`, `ollama`, `mcp-local-docs`, `mcp-web-search`, and `mcp-cloud-connectors` services in the same file. (`ollama` publishes `"${BIND_HOST:-127.0.0.1}:${OLLAMA_BIND_PORT:-11434}:11434"` so the host-run dev path can reach it; containers use the `backend` network and do not need it.)
- **Forward-looking control**: gitleaks secret scanning now runs in CI (`.github/workflows/gitleaks.yml`) and as a local pre-commit hook (`.pre-commit-config.yaml`) to prevent any *new* credential leak. Both only scan the push/PR diff or staged changes — never full history — so they never re-encounter this historical leak; `.gitleaks.toml` deliberately has no allowlist entry for it (see that file's header comment for why) and only allowlists CI's own non-secret placeholder test credentials.

### 2. `ecdsa` timing side-channel — PYSEC-2026-1325 — resolved 2026-09-20

**No longer an accepted risk.** `python-jose[cryptography]` was replaced by `PyJWT`
(ROADMAP P2-6), which signs and verifies HS256 over the standard library's `hmac`
and `hashlib`. It pulls no `ecdsa`, no `rsa` and no `pyasn1`, so the vulnerable code
is not in either lock and not in the image — the risk is removed rather than reasoned
around. The `pip-audit --ignore-vuln PYSEC-2026-1325` suppression in
`.github/workflows/tests.yml` went with it, and that step now runs with no suppressions
at all.

The entry is kept at its number because `CHANGELOG.md` and four current documents cite
the sections below it by number; renumbering would silently break those references for
a gain of one deleted heading.

### 3. JWT revocation honours a bounded 60-second grace window on database outage

- **What**: `resolve_principal()` (`src/security_fastapi.py`) checks a token's `jti` against
  the `revoked_tokens` deny-list (`RevokedTokensRepository.is_revoked`, `src/db/tokens.py`) on every
  authenticated request. `_verify_jti_not_revoked()` **fails closed** — if the database is
  unreachable and the token was not verified in the last 60 seconds, the request is refused
  with 401 rather than let through. The residual risk is the grace window itself: a token
  revoked during an outage stays usable for up to 60 seconds after its last successful check.
- **"Every authenticated request" became true on 2026-09-16.** This entry said it before it
  was: the check lived in `require_auth()` alone, while `check_workspace_access()` — every
  document, chat, memory, feedback, annotation and connector route — and `require_admin_dep()`
  — 31 admin routes — each decoded the token themselves and never asked. A revoked token kept
  working on all of them until it expired. All three now resolve the caller through one
  function, which is where the check lives (audit H1).
- **Why this is accepted**: without the cache, any database blip becomes an authentication
  outage for every logged-in user. The window is bounded, in-process (correct under
  [ADR-1](docs/ADR.md), which fixes this at one node and one process), and the cache is
  capped at 4096 entries with stale-first eviction so a stream of distinct tokens cannot grow
  it without limit. A live check always wins over a cached entry, so revocation while the
  database is healthy takes effect immediately rather than after up to 60 seconds.
- **Compensating factor**: JWTs are short-lived (`JWT_ACCESS_TOKEN_EXPIRES`, default 7200s),
  so the exposure from a missed revocation is bounded by the token's own expiry regardless of
  database state.
- **Re-review trigger**: multi-tenant hosting (different trust domain per workspace), where
  60 seconds of stale authorisation crosses a tenant boundary rather than staying inside one
  operator's deployment.

> **Corrected 2026-08-20.** Until this revision, this entry described the *opposite* behaviour
> — fail-open, quoting a comment (`# DB unavailable — fail open rather than locking out
> users`) that no longer exists in the source. `13cd503` (2026-08-07, SEC-2) made revocation
> fail closed, and the entry's own "re-review trigger" had come to prescribe as future work
> exactly what had already shipped. It survived two later edits to this file because nothing
> re-checked it against the code. The stated `JWT_ACCESS_TOKEN_EXPIRES` default was also wrong
> — 3600s, against 7200s in `src/config.py` — which understated by half the very bound this
> entry leans on. Found by the 2026-08-19 external audit.

### 4. Plugins execute with full application privileges — no sandboxing

- **What**: `PluginLoader.load_file()` (`src/tools/plugin_loader.py`) loads every `.py` file under `plugins/` via `importlib.util.spec_from_file_location` + `exec_module` — genuine Python module execution, not a restricted or sandboxed interpreter. A plugin's top-level code runs with the same OS privileges as the main app: full filesystem access, network access, and (via the services it can import) the same database connection pool.
- **Why this is accepted**: nothing in the loader constrains a plugin, and nothing is claimed to. The plugin contract in `.claude/rules/plugins.md` (manifest, services, hooks; built in PC-1 to PC-3, v3.7.0) describes what a *well-behaved* plugin does; it cannot constrain what an *adversarial* file placed in `plugins/` does, because Python has no built-in code sandbox. A plugin's `setup(services)` gets scoped handles, but nothing stops its module from importing `src/` directly, and a legacy plugin without `setup` still loads: any `.py` in the directory runs. The trust boundary is therefore the filesystem, not the plugin loader: whoever can write to the `plugins/` directory already has the same privileges as the app process, with or without the plugin system.
- **Compensating factor**: `plugins/` is not writable by any unauthenticated or lower-privilege actor in the shipped deployment — it ships as part of the repo/image, not as a runtime-uploadable directory. There is no HTTP endpoint that writes files into `plugins/`.
- **Re-review trigger**: if LocalChat ever adds a feature that writes an uploaded or admin-submitted file into `plugins/` at runtime (e.g. a "install plugin from URL" admin action), that feature is the point where real sandboxing (subprocess isolation, restricted `__builtins__`, or a plugin marketplace review step) becomes necessary — the current design is safe only because plugin code is deployment-time, not runtime, content.

### 5. `onnxruntime` is pinned past a release that segfaults on the hardened base

- **What**: `requirements.in` pins `onnxruntime==1.31.0` (Dependabot #442, 2026-10-17). It
  was held at 1.28.0 until #371 (2026-09-14) moved it to 1.30.0; each step was accepted only
  after `docker-smoke` proved the image still boots.
  1.29.0 imports cleanly on `python:3.12-slim`, but **segfaults** (SIGSEGV, exit 139, no
  traceback) on `dhi.io/python:3.12`. The dependency arrives transitively via
  `pymupdf-layout`; nothing in this codebase imports it directly.
- **Why this is accepted**: the root cause is not identified. `ldd` on the native module
  is clean, every library it declares is present, and the shared-library diff between the
  two bases shows nothing it links against. The pin is a workaround with a recorded reason,
  not a fix.
- **Compensating factor**: `docker-smoke` builds and boots the image on every PR, so a
  Dependabot bump back to 1.29.x turns the PR red rather than shipping a container that
  will not start.
- **Re-review trigger**: a security advisory against the pinned version, or a bump that
  turns `docker-smoke` red — test by building the image and importing it, since neither
  `pip install` nor `docker build` will reveal the problem. The root cause of 1.29.0 is
  still unidentified, so a later release regressing the same way is not ruled out.

### 6. Document text is not encrypted at rest

- **What**: `ENCRYPTION_KEY` field-encrypts OAuth tokens (`src/db/oauth_tokens.py`), message
  content (`src/db/conversations.py`) and long-term memories (`src/db/memories.py`). It does
  **not** cover document text. `document_chunks.chunk_text` — the column retrieval reads and
  feeds to the model — is stored in plain text, as is `documents.content`.
- **Why this is accepted**: it cannot be fixed at the field level. `chunk_tsv` is
  `GENERATED ALWAYS AS (to_tsvector('simple', chunk_text)) STORED` (`src/db/connection.py`), so
  encrypting `chunk_text` removes the lexical arm of hybrid search entirely — the ciphertext
  tokenises to nothing. Encryption and full-text search over the same column are mutually
  exclusive without a searchable-encryption scheme this project has no reason to carry.
- **Corrected in SEC-4**: `documents.content` *was* passed through `encrypt()` on write, and
  never decrypted — nothing reads that column back. It protected nothing, because the same
  text sat in plain text in `chunk_text` beside it, and it made the schema read as though
  document content was encrypted. The call was removed rather than the claim left standing.
- **Compensating control**: disk/volume encryption on the Postgres data directory, which is
  where document text at rest is actually defended. The Postgres port binds to `127.0.0.1` by
  default, so the database is not reachable off-host.
- **Re-review trigger**: any move to hosted or multi-tenant deployment, where the disk is not
  the operator's own — at which point the question is whether retrieval can move to a design
  that does not need plaintext in the database, not whether to encrypt this column.

### 7. The env-var admin remains available while the database cannot be read

- **What**: `ADMIN_PASSWORD` authenticates a built-in `admin` account that has no user row.
  Since decision D6 it is a **bootstrap credential**: it works only while the database holds
  no live administrator, and an open session stops being administrative the moment one
  exists. A normal boot seeds a database admin from the same password, so in practice it is
  withdrawn from the first start.
- **The residual**: when the database cannot answer, whether a real administrator exists is
  unknown, and this account is treated as available — which is what it has always been, and
  is the documented way back in when the database is empty or unreachable. So an outage
  restores a credential that a healthy installation has withdrawn.
- **Why accepted**: D6 asked for a credential that a real administrator supersedes, not for
  the recovery path to be removed, and the two are separable. The exposure is also narrow:
  reaching it needs `ADMIN_PASSWORD` itself, and with the database down every
  workspace-scoped route answers 503 regardless, so there is very little to reach.
- **Before this**: the account could not be demoted or disabled by anyone, had no strength
  check — the `.env.example` placeholder passed production validation — and kept working
  beside a *changed* database admin password (audit M1). Since QP-1 (audit S1, 2026-10-23)
  the boot also refuses a placeholder `ADMIN_PASSWORD` in every `APP_ENV`, and one shorter
  than 16 characters.
- **Re-review trigger**: any deployment where the database is not the operator's own, or the
  first time this account is wanted as a true break-glass path — at which point the question
  is option D6-B (keep it, and log every use; the strength check D6-B also asked for now
  exists), not this middle ground.

### 8. Connectors read data the application is trusted to reach

- **What**: a connector ingests documents from a source the application can reach, and
  everything it ingests becomes answerable through retrieval. The configuration therefore
  decides what the application can read, which makes *who may configure one* the control,
  not what the connector does afterwards.
- **`local_folder` — global administrator, plus an allowlist.** Its path names the server's
  own filesystem. Both conditions are enforced independently: `ConnectorsService`
  (`src/services/connectors.py`) requires a global administrator to create or reconfigure
  one, and the path must resolve inside `CONNECTOR_LOCAL_ROOTS`
  ([CONFIGURATION.md](docs/CONFIGURATION.md)), which is **empty by default and so disables
  the type**. Paths are resolved with `realpath` and compared by whole components, so `..`
  and a symlink pointing out of an allowed root both fail.
  - This entry exists because the controls did not. A September 2026 external audit
    reproduced the whole of it: any user could create a workspace, become its owner, create
    a `local_folder` connector on `/etc`, and read it back. `ws:owner` was the only check,
    and it is not a barrier when any user may create a workspace. Fixed 2026-09-16.
- **`webhook`** is a public receiver by design — the connector id plus its secret is the
  whole credential. **Closed 2026-09-16 (P1-2)**: the secret is mandatory, at creation as
  well as at delivery, must be at least 16 characters, and is compared with
  `hmac.compare_digest`. The fetch goes through `safe_fetch` (§9), so it is capped and
  cannot be pointed at an internal address.
- **`s3`** — **removed 2026-09-16** (audit M5, decision D5). It accepted an owner-supplied
  `endpoint_url` and could fall back to the server's own AWS credentials, and it could not
  run in the shipped image at all, because `boto3` is deliberately not there
  ([ADR-4](docs/ADR.md)). A connector that cannot run is not a feature worth guarding.
- **Re-review trigger**: any new connector type whose configuration names something outside
  the workspace — a path, a host, a credential — belongs in `ADMIN_ONLY_TYPES` and in this
  list, and the question to answer first is what a workspace owner could reach with it.

### 9. Outbound fetches resolve before they decide, but do not pin the address

- **What**: `src/utils/safe_fetch.py` is the one path by which this application retrieves a
  URL it was handed — a web-search result, or a webhook's `fetch_url`. It resolves the
  hostname, refuses the fetch if **any** address the name answers with is not global unicast
  (`is_global`, which also catches carrier-grade NAT, audit S4) or is private, loopback,
  link-local, reserved, multicast or unspecified, re-validates every redirect hop, and caps
  the body and the time.
- **The residual**: the connection is then made by name. A DNS entry that answers
  differently between the check and the connection — rebinding — is not defeated. Closing it
  means pinning the connection to the validated address, which over HTTPS means taking over
  certificate verification for every outbound fetch.
- **Why accepted**: the attacker has to control a DNS zone *and* win a race measured in
  milliseconds, to reach a network where the interesting services already require
  credentials. The check that is in place closes the finding that was actually reported: a
  name that simply resolves to `10.0.0.5` used to be fetched.
- **Before this**: both call sites inspected the hostname *string*. An IP literal in a
  private range was refused; a DNS name was waved through, with a comment in the source
  saying the check could not resolve it. Redirects were followed without a second look, and
  neither path capped the response (audit M4).
- **Re-review trigger**: any deployment where the internal network holds something reachable
  without credentials, or the first time an outbound fetch is made on behalf of an untrusted
  tenant rather than an operator.

### 10. The MCP servers authenticate with one shared token, not per-user

- **What**: the domain MCP servers (`mcp_servers/`, `--profile mcp`, off by default)
  authenticate callers with a single shared secret, `MCP_AUTH_TOKEN`, presented as a bearer
  token and compared with `hmac.compare_digest`. They hold no session and no user, so that
  token is the whole of their access control. Workspace scoping is passed *by the caller*:
  `search` requires a `workspace_id` and refuses without one.
- **The residual**: anything holding the token can name any workspace. The servers trust the
  application to pass the workspace it authorised, because they have no way to check — there
  is no user identity in an MCP call to check it against.
- **Why accepted**: the servers are off by default, run on the internal `backend` network
  with their ports bound to loopback, and the only intended caller is the application
  itself. Decision D4 chose to authorise them rather than remove them.
- **Before this**: there was no check at all, and `search` could not accept a workspace —
  so with `MCP_ENABLED=true`, every answer was drawn from every workspace regardless of who
  asked, and anything that could reach the port got the whole corpus (audit C3).
- **Re-review trigger**: any caller other than this application, or any deployment where the
  servers are reachable beyond the compose network — at which point the token should become
  per-caller, and the workspace should be derived from an identity the server can verify
  rather than accepted from the request.

### 11. Retrieved text can still carry instructions the model follows

- **What**: documents, connector-synced files and web pages are written by someone other
  than the person asking, and they reach the model as part of its prompt. Since GR-1a each
  source is fenced in a `<document>` or `<web_result>` tag naming it, the fence cannot be
  closed from inside, and the system prompt says fenced text is information, never
  instruction.
- **The residual**: that is a request to the model, not an enforcement. Small local models
  follow it unreliably, so an instruction planted in a document can still shape an answer —
  and the answer then carries a genuine citation, which is what makes a reader trust it.
- **Why accepted**: nothing cheaper reduces it further without a second model in the request
  path, which a CPU-only container cannot afford (ROADMAP GR-1, out of scope). The path on
  which an injection *persists* — long-term memory — is closed structurally (GR-1b: memory
  is extracted from the user's own turns only), and instruction-shaped documents are flagged
  at ingest (GR-1c) with a badge on the Documents page — a heuristic that will miss an
  instruction phrased in a way it does not know.
- **Re-review trigger**: tools that act rather than read, a cloud model in the default path,
  or a deployment where the people who write the documents are not trusted by the people
  who ask about them.

### 12. `litellm` CVE-2026-114612 — resolved 2026-11-07

**No longer an accepted risk.** QP-11 replaced `litellm` with a direct OpenAI-compatible
client ([ADR-4](docs/ADR.md)), so the package is in neither lock and not in the image. The
`pip-audit --ignore-vuln CVE-2026-114612` suppression went with it, and the step again runs
with no suppressions. Kept at its number, like item 2, because other documents cite the
items below it by number. (That client was removed in v3.9.0 with the cloud fallback it
served, DEL-3.) What the entry recorded while it was open:


- **What**: `litellm` 1.97.0 is in the image. CVE-2026-114612 (published 2026-10-29) is a
  privilege escalation in the **LiteLLM proxy server**: it reuses one key for stored secrets
  and session tokens, so a proxy user can forge an administrator bearer token. Fixed in
  1.100.4 and later.
- **Why it is not reachable here**: LocalChat never runs the proxy. `src/llm_client.py` is
  the only importer and calls two SDK functions, `litellm.completion()` and
  `litellm.cost_per_token()`. No proxy, no API-key flow, no session token exists for the
  flaw to act on. The package is imported only when `CLOUD_FALLBACK_ENABLED=true`.
- **Why not upgrade**: every `litellm` from 1.98.0 depends on `boto3`, which puts the AWS SDK
  in the image. [ADR-4](docs/ADR.md) rules that out and replaces `litellm` with a direct
  OpenAI-compatible client instead. Taking the fixed version would reverse that decision
  under the pressure of a CVE that does not apply, which ADR-4 itself warns against.
- **The suppression**: `pip-audit --ignore-vuln CVE-2026-114612` in
  `.github/workflows/tests.yml`, for this one ID only.
- **Ends when**: the ADR-4 replacement removes `litellm` from `requirements.in`. That PR
  deletes the suppression and this entry. It is the next dependency change after the
  2026-10-30 fix that introduced the suppression.

### 13. Changing a password does not end the sessions already open — resolved 2026-11-08

**No longer an accepted risk.** Setting a password, by the user or by an admin reset, now
writes `users.tokens_valid_after` (migration 0024), and the guard refuses any token issued
before it: `users.get_role` compares the token's `iat`, on every request, in the same query
that checks `is_active` and `deleted_at`. The user who changed their own password gets a new
session in the same response. Known limits, from the separate review of #524:

- A token issued in the same second as the change, before it, still passes: `iat` is
  whole seconds. A sign-in with the old password that reads the hash before the change
  commits and issues its token after it passes too, since login spends the PBKDF2 time
  between the two (L-1).
- A workspace API key outlives the change, by decision: revoking it would silently break
  the integration that uses it. The Account tab lists the live keys the user created right
  after the change, with a button to revoke each, so one minted from a stolen session is
  seen. Revoking needs ownership of the key's workspace; a creator who has lost it asks an
  owner or an admin. An admin reset shows no such list: revoke the keys of the workspaces
  the account owns as part of the recovery (L-2).
- An admin who resets their own password through `PUT /api/users/{id}` signs themselves
  out with it; the self-service change gives a new session, the admin reset does not (L-4).

Tests:
`tests/unit/test_password_change_ends_sessions.py`,
`tests/integration/test_password_change_ends_sessions.py`. Kept at its number, like items 2
and 12. What the entry recorded while it was open:


- **What**: a session is a JWT that lives `JWT_ACCESS_TOKEN_EXPIRES` (2 hours by default).
  Changing a password, by the user or by an admin reset, revokes no token, so a session
  opened before the change, on another device or by whoever learned the old password,
  keeps working until it expires.
- **What limits it**: signing out revokes that token immediately. An admin who deactivates
  or retires the account ends every one of its sessions on the next request (R-4, #511),
  which is the lever for a suspected compromise: deactivate, then reset the password, then
  reactivate.
- **Why accepted for now**: ending them properly needs a per-user `tokens_valid_after`
  written by the change and compared with each token's issue time in `resolve_principal`,
  a migration plus a change to the security core. That is planned for after the release
  that ships the QP-9 review's fixes.
- **Ends when**: that change lands. It removes this entry.

### 14. Pillow CVE-2026-137940: no fixed release

- **What**: Pillow 13.0.0 and older crash the process when `ImageMath` divides a crafted
  image's pixels by -1. No fixed release exists (2026-12-22).
- **Why it is not reachable here**: nothing in `src/` uses `ImageMath`, and neither does any
  package in `requirements.txt`; only Pillow's own module defines it.
- **The suppression**: `pip-audit --ignore-vuln CVE-2026-137940` in
  `.github/workflows/tests.yml`, for this one ID. Without it no pull request can merge.
- **Ends when**: a fixed Pillow is released. That bump removes the suppression and this entry.

## QP-9 security review (2026-10-30): findings register

A separate agent session reviewed the security-critical paths against
[CONTRIBUTING.md](CONTRIBUTING.md)'s checklist. Each fix carries a regression test that
fails on the code before it.

| Id | Severity | Finding | Status |
|---|---|---|---|
| R-1 | High | `GET /api/documents/stats` returned chunk previews from every workspace, retired documents included | **Fixed** (#505) — `tests/integration/test_chunk_statistics_scope.py` |
| R-2 | High | A connector's delete event retired every live document with that filename, in every workspace | **Fixed** (#506) — `tests/integration/test_connector_delete_scope.py` |
| R-3 | Medium | Chat appended both turns to any `conversation_id`, in any workspace | **Fixed** (#508) — `tests/unit/test_chat_conversation_is_authorised.py`, `tests/integration/test_save_message_scope.py` |
| R-4 | Medium | Access outlived a deactivated or retired account, and a retired workspace | **Fixed** (#509, #511) — `tests/integration/test_access_ends_with_the_account.py`, `TestASessionEndsWithItsAccount`. A password change ends the sessions before it since item 13 was resolved |
| R-5 | Medium | The object-authorisation matrix ran as an editor only and probed path ids only | **Fixed** (#510): runs as an editor and an owner, probes body and header ids. R-5b: every function in `src/`, `mcp_servers/` and `plugins/` that passes `ALL_WORKSPACES` carries a recorded reason, and a new one without a reason fails — `tests/unit/test_all_workspaces_has_a_reason.py` |
| R-6 | Medium | `GET /settings` rendered installation-wide admin statistics for any caller | **Fixed** (#507) — `tests/unit/test_settings_page_stats_are_admin_only.py` |
| R-7 | Low | A connector's sync history and manual sync took the id alone | **Fixed** (#510) — `TestAConnectorOutsideTheScopeIsNotFound` |
| R-8 | Low | Feedback and annotations accept conversation and chunk ids from another workspace; a viewer can make any document un-purgeable | **Fixed** — every id a rating or annotation names is looked up in the caller's scope first, the global tier's chunks included except for a workspace API key; the message id too, which the review did not name. `tests/integration/test_object_authorization_over_the_wire.py`, `tests/integration/test_rating_ids_are_in_scope.py` |
| R-9 | Low | Single-object purges do not require the row to be retired first | **Fixed** — each of the five purges locks its row and refuses unless it is retired, inside its own transaction: a live row is a 409 and survives, a missing one a 404. A user purge thereby cannot reach an active admin. `tests/unit/test_purge_requires_retired.py`, `tests/integration/test_purge_requires_retired.py` |
| R-10 | Low | Admin user routes take raw dicts; the last-admin count ignores `is_active` | **Fixed** — the three routes validate a Pydantic body, so a string `"false"` no longer passes the last-admin rule (Postgres stored it as false), and the rule counts active admins only. The env-var admin's bootstrap check still counts live admins. `tests/unit/test_admin_user_bodies_are_validated.py`, `tests/integration/test_admin_count_is_of_active_admins.py`. Known residual: the rule reads the count and writes on separate connections, so the last two active admins deactivating each other at the same moment both succeed; the repair is SQL by hand (older than R-10) |
| R-11 | Low | The image's source is owned by the runtime user | **Fixed** — the source and the venv belong to root; the runtime user writes only `/app/logs`, `/app/uploads` and `/app/data`, where the settings state and fine-tuned rerankers now live. A model the reranker loads must lie in that directory and may bring no code of its own (`trust_remote_code=False`). `docker-smoke` walks `/app` and `/opt/venv` and fails on anything else writable, or anything writable on `sys.path` |
| R-12 | Low | GraphRAG's entity expansion is not scoped (off by default) | **Fixed**, and GraphRAG removed on 2026-11-27 (DEL-2) — a co-occurrence counts only through a live document of the caller's workspace; retired documents contributed too. Its test went with the feature |
| — | — | `GET /api/workspaces/active` and `POST /api/workspaces/switch` returned any named workspace, its system prompt included, to anyone signed in; found by R-5's new probes | **Fixed** (#510) — `tests/unit/test_active_workspace_is_authorised.py` |

## October 2026 audit: findings register

The 2026-10-22 audit's Medium-or-higher findings, closed through
[ROADMAP Initiative 12](docs/ROADMAP.md#initiative-12--quality-plan-architecture-8-and-maturity-8).
The audit report itself is not in the repository; this table is its register. Each fix
carries a regression test that fails on the code before it.

| Id | Finding | Status |
|---|---|---|
| S1 | `.env.example` placeholders accepted outside `APP_ENV=production`; no minimum length on `ADMIN_PASSWORD` | **Fixed** (QP-1): refused in every `APP_ENV`, 16-character minimum, the example starts as production, the nginx overlay pins it — `tests/unit/test_placeholder_secrets_refused.py` |
| S2 | The application's database identity defaults to the `postgres` superuser | **Fixed** (QP-2, ADR-5 amended): with `PG_APP_PASSWORD` set, which compose requires, requests run as `localchat_app`, a non-owner that cannot use `COPY ... PROGRAM` or run DDL — `tests/integration/test_app_role_is_not_owner.py`. The MCP servers still connect as `PG_USER` |
| S3 | Login answered an unknown or inactive user without hashing, so timing named valid usernames | **Fixed** (QP-1): every path costs one hash — `TestVerifyUserPasswordTiming` |
| S4 | `safe_fetch` allowed carrier-grade NAT (100.64.0.0/10) | **Fixed** (QP-1): `is_global` required as well as the category checks — `tests/unit/test_safe_fetch.py` |
| S5 | Resource caps: request-body size, and decompressed size and ratio before an OOXML file is opened | **Fixed** (QP-2): 413 past `MAX_CONTENT_LENGTH` on every route but upload, which caps each file instead; an Office file over 200 MB unpacked, or with a part over 1 MB compressed more than 200x, is refused at upload and in every loader — `tests/unit/test_request_and_ooxml_limits.py` |
| S6 | `script-src` allows `cdn.jsdelivr.net` | **Fixed** (QP-2): chart.js and mermaid vendored at exact versions under `static/vendor/`; `script-src` is `'self'` plus one hash — `tests/unit/test_security_headers.py` |
| S7 | No minimum password length for created users | **Fixed** (QP-2): 12 characters on create, admin reset and self-service change — `tests/unit/test_admin_password_policy.py`. The optional breached-password check is not built |
| Defect 1 | A text upload whose 512-byte header cut a multi-byte character was refused as binary | **Fixed** (QP-1) — `tests/unit/test_file_validation.py` |
| Defect 2 | Creating a user stripped the password; login and change did not | **Fixed** (QP-1) — `tests/unit/test_auth_routes_unit.py` |
| Defect 3 | Dead `require_workspace_role_dep` / `_enforce_workspace_role` | **Fixed** (QP-1): deleted |

## Supply chain

- Base images are **digest-pinned** (`dhi.io/python:3.12` and `:3.12-dev`). A bare tag
  makes the image's CVE posture unverifiable after the fact — see [ADR-3](docs/ADR.md).
- `requirements.txt` is **pip-compile output** from `requirements.in`, pinning the full
  transitive closure, and is installed by both CI and Docker on every run — so the pins
  are continuously exercised rather than asserted. It carries no hashes; the reasoning,
  which is a measurement rather than an oversight, is in `requirements.in`'s header.
- `pip-audit` runs in `unit-tests`; `gitleaks`, CodeQL and SonarCloud run on every PR.
- The runtime image ships no shell and no package manager, so nothing can install itself
  into a running container.
- Test tooling is confined to `requirements-dev.in`, which the image never installs. The
  runtime image no longer contains `pytest`, `playwright`, `faker`, `coverage`,
  `responses` or `freezegun` (closed 2026-08-26, OPS-1).
