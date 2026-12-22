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

The items below are known and accepted, each with its reason and what would change that; one
marked **Open** is not accepted and has a fix under way. Items keep their number for good,
because code, tests and documents cite them by it. Numbers 2 and 12 are resolved; they are in
the [security register](docs/history/SECURITY_REGISTER.md), with every finding of past reviews
and where its fix landed.

Check each entry against the source when you edit this file. An entry that is merely old reads
exactly like one that is still true.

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

### 3. JWT revocation honours a bounded 60-second grace window on database outage

- **What**: `resolve_principal()` (`src/security_fastapi.py`) checks a token's `jti` against
  the `revoked_tokens` deny-list (`RevokedTokensRepository.is_revoked`, `src/db/tokens.py`) on every
  authenticated request. `_verify_jti_not_revoked()` **fails closed** — if the database is
  unreachable and the token was not verified in the last 60 seconds, the request is refused
  with 401 rather than let through. The residual risk is the grace window itself: a token
  revoked during an outage stays usable for up to 60 seconds after its last successful check.
- All three guards resolve the caller through this one function, so the check covers every
  authenticated route.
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

### 4. Plugins execute with full application privileges — no sandboxing

- **What**: `PluginLoader.load_file()` (`src/tools/plugin_loader.py`) loads every `.py` file under `plugins/` via `importlib.util.spec_from_file_location` + `exec_module` — genuine Python module execution, not a restricted or sandboxed interpreter. A plugin's top-level code runs with the same OS privileges as the main app: full filesystem access, network access, and (via the services it can import) the same database connection pool.
- **Why this is accepted**: nothing in the loader constrains a plugin, and nothing is claimed to. The plugin contract in `.claude/rules/plugins.md` (manifest, services, hooks; built in PC-1 to PC-3, v3.7.0) describes what a *well-behaved* plugin does; it cannot constrain what an *adversarial* file placed in `plugins/` does, because Python has no built-in code sandbox. A plugin's `setup(services)` gets scoped handles, but nothing stops its module from importing `src/` directly, and a legacy plugin without `setup` still loads: any `.py` in the directory runs. The trust boundary is therefore the filesystem, not the plugin loader: whoever can write to the `plugins/` directory already has the same privileges as the app process, with or without the plugin system.
- **Compensating factor**: `plugins/` is not writable by any unauthenticated or lower-privilege actor in the shipped deployment — it ships as part of the repo/image, not as a runtime-uploadable directory. There is no HTTP endpoint that writes files into `plugins/`.
- **Re-review trigger**: if LocalChat ever adds a feature that writes an uploaded or admin-submitted file into `plugins/` at runtime (e.g. a "install plugin from URL" admin action), that feature is the point where real sandboxing (subprocess isolation, restricted `__builtins__`, or a plugin marketplace review step) becomes necessary — the current design is safe only because plugin code is deployment-time, not runtime, content.

### 5. `onnxruntime` is pinned past a release that segfaults on the hardened base

- **What**: `requirements.in` pins `onnxruntime`. Release 1.29.0 imports cleanly on
  `python:3.12-slim`, but **segfaults** (SIGSEGV, exit 139, no traceback) on
  `dhi.io/python:3.12`. The dependency arrives transitively via `pymupdf-layout`; nothing in
  this codebase imports it directly.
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
- `documents.content` is not encrypted either: the same text is in `chunk_text` beside it, so
  encrypting it would protect nothing.
- **Compensating control**: disk/volume encryption on the Postgres data directory, which is
  where document text at rest is actually defended. The Postgres port binds to `127.0.0.1` by
  default, so the database is not reachable off-host.
- **Re-review trigger**: any move to hosted or multi-tenant deployment, where the disk is not
  the operator's own — at which point the question is whether retrieval can move to a design
  that does not need plaintext in the database, not whether to encrypt this column.

### 7. The env-var admin remains available while the database cannot be read

- **What**: `ADMIN_PASSWORD` authenticates a built-in `admin` account that has no user row.
  It is a **bootstrap credential**: it works only while the database holds
  no live administrator, and an open session stops being administrative the moment one
  exists. A normal boot seeds a database admin from the same password, so in practice it is
  withdrawn from the first start.
- **The residual**: when the database cannot answer, whether a real administrator exists is
  unknown, and this account is treated as available. So an outage
  restores a credential that a healthy installation has withdrawn.
- **Why accepted**: it is meant to be superseded by a real administrator, and it
  stays the recovery path when the database is empty or unreachable. The exposure is narrow:
  reaching it needs `ADMIN_PASSWORD` itself, and with the database down every
  workspace-scoped route answers 503 regardless, so there is very little to reach.
- **Compensating control**: the boot refuses a placeholder `ADMIN_PASSWORD` in every
  `APP_ENV`, and one shorter than 16 characters.
- **Re-review trigger**: any deployment where the database is not the operator's own, or the
  first time this account is wanted as a true break-glass path — at which point the question
  is whether to keep it and log every use, not this middle ground.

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
  Workspace ownership alone is no barrier here, because any user may create a workspace.
- **`webhook`** is a public receiver by design — the connector id plus its secret is the
  whole credential. The secret is mandatory, at creation as well as at delivery, must be at
  least 16 characters, and is compared with `hmac.compare_digest`. The fetch goes through
  `safe_fetch` (item 9), so it is capped and
  cannot be pointed at an internal address.
- **Re-review trigger**: any new connector type whose configuration names something outside
  the workspace — a path, a host, a credential — belongs in `ADMIN_ONLY_TYPES` and in this
  list, and the question to answer first is what a workspace owner could reach with it.

### 9. Outbound fetches resolve before they decide, but do not pin the address

- **What**: `src/utils/safe_fetch.py` is the one path by which this application retrieves a
  URL it was handed — a web-search result, or a webhook's `fetch_url`. It resolves the
  hostname, refuses the fetch if **any** address the name answers with is not global unicast
  (`is_global`, which also catches carrier-grade NAT) or is private, loopback,
  link-local, reserved, multicast or unspecified, re-validates every redirect hop, and caps
  the body and the time.
- **The residual**: the connection is then made by name. A DNS entry that answers
  differently between the check and the connection — rebinding — is not defeated. Closing it
  means pinning the connection to the validated address, which over HTTPS means taking over
  certificate verification for every outbound fetch.
- **Why accepted**: the attacker has to control a DNS zone *and* win a race measured in
  milliseconds, to reach a network where the interesting services already require
  credentials. A name that simply resolves to a private address is refused.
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
  itself.
- **Re-review trigger**: any caller other than this application, or any deployment where the
  servers are reachable beyond the compose network — at which point the token should become
  per-caller, and the workspace should be derived from an identity the server can verify
  rather than accepted from the request.

### 11. Retrieved text can still carry instructions the model follows

- **What**: documents, connector-synced files and web pages are written by someone other
  than the person asking, and they reach the model as part of its prompt. Each
  source is fenced in a `<document>` or `<web_result>` tag naming it, the fence cannot be
  closed from inside, and the system prompt says fenced text is information, never
  instruction.
- **The residual**: that is a request to the model, not an enforcement. Small local models
  follow it unreliably, so an instruction planted in a document can still shape an answer —
  and the answer then carries a genuine citation, which is what makes a reader trust it.
- **Why accepted**: nothing cheaper reduces it further without a second model in the request
  path, which a CPU-only container cannot afford. The path on
  which an injection *persists* — long-term memory — is closed structurally (memory
  is extracted from the user's own turns only), and instruction-shaped documents are flagged
  at ingest with a badge on the Documents page — a heuristic that will miss an
  instruction phrased in a way it does not know.
- **Re-review trigger**: tools that act rather than read, a cloud model in the default path,
  or a deployment where the people who write the documents are not trusted by the people
  who ask about them.

### 13. **Open:** what a password change does not end

- **What**: setting a password, by the user or by an admin reset, refuses every token issued
  before it: `users.get_role` compares the token's issue time with `users.tokens_valid_after`
  on every request. Three things outlive the change.
  - A token issued in the same second as the change, because issue times are whole seconds, or
    by a sign-in with the old password that was already being checked when the change landed.
  - A workspace API key: it resolves without looking at its creator, so one minted from a
    stolen session keeps working.
  - A presence stream (`/api/workspaces/{id}/presence`), which is authorised once, when it
    opens. It keeps streaming member ids, as it also does after a sign-out or a deactivation.
- **Status**: the first is accepted, being a window of about a second. The other two are open.
  The presence stream is to be removed, since no page uses it. A password change is to show the
  user the active API keys they created, with a way to revoke them. It will not revoke keys by
  itself, because that would silently break the integrations that use them.
- **After a suspected compromise**: reset the password, then revoke the API keys of every
  workspace the account owns.
- **Re-review trigger**: a workspace API key that carries more than its workspace.

### 14. Pillow CVE-2026-137940: no fixed release

- **What**: Pillow 13.0.0 and older crash the process when `ImageMath` divides a crafted
  image's pixels by -1. No fixed release exists (2026-12-22).
- **Why it is not reachable here**: nothing in `src/` uses `ImageMath`, and neither does any
  package in `requirements.txt`; only Pillow's own module defines it.
- **The suppression**: `pip-audit --ignore-vuln CVE-2026-137940` in
  `.github/workflows/tests.yml`, for this one ID. Without it no pull request can merge.
- **Ends when**: a fixed Pillow is released. That bump removes the suppression and this entry.

### 15. Two administrators can deactivate each other at the same moment

- **What**: the rule that keeps one active administrator reads the count and writes on separate
  connections. If the last two deactivate each other at the same moment, both succeed.
- **Why accepted**: it needs both administrators to act together, and it exposes nothing. The
  repair is one SQL update.
- **Re-review trigger**: any change to how administrators are deactivated or retired.

### 16. **Open:** the MCP servers connect as the schema owner

- **What**: the application's requests run as `localchat_app`, which owns nothing. The MCP
  servers still connect as `PG_USER`, by default the `postgres` superuser.
- **Status**: open, not accepted. A compromised MCP server would hold owner rights on the
  database. The fix is to connect them with a role that owns nothing, as the application does.
- **Until then**: they are off by default, reachable only on the internal network, and read
  through the same workspace scope as the application (item 10).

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
- Test tooling is confined to `requirements-dev.in`, which the image never installs.
