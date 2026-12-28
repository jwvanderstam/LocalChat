# Security register: resolved findings

What two reviews found and where each fix landed, and the accepted risks that have since been
resolved. This is a record: each text is as it stood in [SECURITY.md](../../SECURITY.md) when
it moved here. The risks that still apply are there, and item numbers here are the numbers
they had in that file.

## QP-9 security review (2026-10-30): findings register

A separate agent session reviewed the security-critical paths against
[CONTRIBUTING.md](../../CONTRIBUTING.md)'s checklist. Each fix carries a regression test that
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
[ROADMAP Initiative 12](ROADMAP_V3.md#initiative-12--quality-plan-architecture-8-and-maturity-8).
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

## Resolved risks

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

### 10. The MCP servers authenticate with one shared token, not per-user — resolved 2026-12-23

**Resolved by removing the servers** (#601). None of the three could search as shipped. What
the entry recorded while it was open:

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

### 12. `litellm` CVE-2026-114612 — resolved 2026-11-07

**No longer an accepted risk.** QP-11 replaced `litellm` with a direct OpenAI-compatible
client ([ADR-4](../ADR.md)), so the package is in neither lock and not in the image. The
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
  in the image. [ADR-4](../ADR.md) rules that out and replaces `litellm` with a direct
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
- A workspace API key outlives the change: a key resolves without looking at its
  creator, so one minted from a stolen session keeps working. Revoke the keys of the
  workspaces the account owns as part of the recovery (L-2).
- A presence stream (`/api/workspaces/{id}/presence`) is authorised once, when it opens,
  so one opened before the change keeps streaming member ids after it, as it already did
  after a sign-out or a deactivation (L-3, older than this change).
- An admin who resets their own password through `PUT /api/users/{id}` signs themselves
  out with it; the self-service change gives a new session, the admin reset does not (L-4).

Since #600 the presence stream is gone (L-3), and a user who changes their password is shown
the live API keys they created (L-2). What remains accepted is item 13 in SECURITY.md.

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

### 16. The MCP servers connect as the schema owner — resolved 2026-12-23

**Resolved by removing the servers** (#601): in the compose stack, only the application's
boot still uses `PG_USER`. What the entry recorded while it was open:

- **What**: the application's requests run as `localchat_app`, which owns nothing. The MCP
  servers still connect as `PG_USER`, by default the `postgres` superuser.
- **Status**: open, not accepted. A compromised MCP server would hold owner rights on the
  database. The fix is to connect them with a role that owns nothing, as the application does.
- **Until then**: they are off by default, reachable only on the internal network, and read
  through the same workspace scope as the application (item 10).

### 5. `onnxruntime` is pinned past a release that segfaults on the hardened base — resolved 2026-12-28

**Resolved by removing the package.** It came along with a PDF extractor that no upload ever
reached. What the entry recorded while it was open:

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

## Corrections

### Item 3: revocation

> **Corrected 2026-08-20.** Until this revision, this entry described the *opposite* behaviour
> — fail-open, quoting a comment (`# DB unavailable — fail open rather than locking out
> users`) that no longer exists in the source. `13cd503` (2026-08-07, SEC-2) made revocation
> fail closed, and the entry's own "re-review trigger" had come to prescribe as future work
> exactly what had already shipped. It survived two later edits to this file because nothing
> re-checked it against the code. The stated `JWT_ACCESS_TOKEN_EXPIRES` default was also wrong
> — 3600s, against 7200s in `src/config.py` — which understated by half the very bound this
> entry leans on. Found by the 2026-08-19 external audit.
