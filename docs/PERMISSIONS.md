# Route Permission Matrix

Every row is the guard actually present in the handler, not an intention. A test,
`tests/unit/test_permissions_doc_matches_routes.py`, fails when a route has no row, a row has
no route, or the counts are wrong. Add the row in the same PR as the route.

> **When no workspace is named.** A request that sends no `X-Workspace-ID` resolves to the
> caller's own first workspace, and only then to the global default.

> **`public` means "no declared guard".** `/metrics` and `/metrics.json` authorise inside a
> helper, `_check_metrics_auth()`. Read the handler before concluding that a route is open.

## The levels

| Level | Meaning | Mechanism |
|---|---|---|
| `public` | No credentials required. Every entry is deliberate — see [the list](#routes-you-can-reach-without-signing-in). | none |
| `authenticated` | Any logged-in user. Used where no workspace context exists yet. | `require_auth` |
| `ws:viewer` / `ws:editor` / `ws:owner` | Membership of the active workspace, at that level or higher. | `check_workspace_access` via `_authz.deny()` |
| **`admin`** | Global `users.role = 'admin'`. Node-wide operations. | `require_admin_dep` |

> **Two connector rows carry a condition the level column cannot express.** Creating a
> `local_folder` connector, or changing an existing one's `config`, additionally requires a
> **global administrator** — the row's `ws:owner` is the floor, not the whole rule. The
> reason is that any user may create a workspace and become its owner, so `ws:owner` is no
> barrier at all for a decision that names a path on the server's own filesystem (audit C4,
> decision D3). The path must also resolve inside `CONNECTOR_LOCAL_ROOTS`, which is empty by
> default and therefore disables the type. Enforced by `ADMIN_ONLY_TYPES` in
> `src/services/connectors.py`; covered by `tests/unit/test_local_folder_least_privilege.py`.
>
> **Contributing to the global knowledge tier is `admin` for the same reason** (GKB-2,
> decided 2026-10-19). The ticket said workspace owner, but the tier is read by every
> workspace, so an owner-only guard would let any user publish to everyone. Withdrawing a
> contribution (`DELETE .../contributions`) only narrows the tier and stays `ws:owner`.

**Two kinds of principal reach the `ws:*` levels.** A *user*, whose role comes from
`workspace_members`; and a *workspace API key*, which carries its own role and is pinned to
one workspace (see [WORKSPACE_API_KEYS.md](WORKSPACE_API_KEYS.md)). A key never receives the
global-admin short-circuit and can never reach a second workspace, so every `admin` row below
is closed to keys by construction.

Global `admin` short-circuits every workspace check, so an admin passes all `ws:*` rows but one:
`POST /mcp` admits workspace API keys only, and refuses every user session.

## Distribution

| Level | Routes |
|---|---|
| **admin** | 34 |
| public | 21 |
| ws:viewer | 21 |
| ws:owner | 20 |
| ws:editor | 11 |
| authenticated | 9 |
| **Total** | **116** |

## Routes you can reach without signing in

These 21 routes are public **by decision**, each for a stated reason:

| Routes | Why public |
|---|---|
| `web`: `/`, `/chat`, `/documents`, `/models`, `/settings`, `/docs`, `/favicon.ico` | SPA shells. They carry no data; every API call they make is itself guarded. |
| `settings`: `/health` | The container healthcheck calls it with no credentials. |
| `settings`: `/metrics`, `/metrics.json` | **Conditionally public.** Both call `_check_metrics_auth()` (`src/monitoring.py`) before answering. With `METRICS_TOKEN` empty — the default — they are open, so Prometheus can scrape without a header. Set it and they admit two callers: a `Bearer` token matching `METRICS_TOKEN`, or an authenticated **admin** session. The second is not a loophole but the dashboard — a browser holds an httpOnly cookie and cannot present the token, and shipping it to the page would publish the secret. Everything else gets 403. |
| `docs`: `/`, `/{slug}`, `/{slug}/fragments/{...}` | Serves the same markdown that is public in the repository. |
| `oauth`: `microsoft/callback`, `google/callback` | The identity provider redirects here and carries no bearer token. `authorize`, `status` and `disconnect` **do** require authentication. |
| `connector`: `/connectors/{id}/webhook` | External systems POST here. Authenticity is the webhook's own concern, not the session's. |
| `auth`: `/auth/login` | The route that establishes a session cannot require one. Rate-limited (`RATELIMIT_LOGIN`, 10/min) and returns one message for both unknown-user and wrong-password, so it is not a username oracle. |
| `web`: `/login` | The login page must render without a session, or the 401 redirect loops. |
| `web`: `/.well-known/security.txt` | RFC 9116: tells someone who found a vulnerability where to report it. They have no account. |
| `auth`: `/logout`, `/users/me/password` | Self-service; both resolve and verify the caller internally. |

## Full table

| Module | Method | Path | Minimum role |
|---|---|---|---|
| `annotation` | POST | `/annotations` | ws:editor |
| `annotation` | GET | `/chunks/{chunk_id}/annotations` | ws:viewer |
| `annotation` | DELETE | `/annotations/{annotation_id}` | ws:editor |
| `api` | GET | `/status` | authenticated |
| `api` | POST | `/chat` | ws:viewer |
| `api` | GET | `/plugins` | **admin** |
| `api` | POST | `/plugins/reload` | **admin** |
| `auth` | POST | `/users` | **admin** |
| `auth` | GET | `/users` | **admin** |
| `auth` | GET | `/users/me` | ws:viewer |
| `auth` | GET | `/users/{user_id}` | **admin** |
| `auth` | PUT | `/users/{user_id}` | **admin** |
| `auth` | DELETE | `/users/{user_id}/purge` | **admin** |
| `auth` | DELETE | `/users/{user_id}` | **admin** |
| `auth` | POST | `/users/me/password` | public |
| `auth` | GET | `/users/{user_id}/workspaces` | **admin** |
| `auth` | POST | `/users/{user_id}/workspaces` | **admin** |
| `auth` | DELETE | `/users/{user_id}/workspaces/{workspace_id}` | **admin** |
| `auth` | POST | `/auth/login` | public |
| `auth` | POST | `/logout` | public |
| `connector` | GET | `/connectors/available` | ws:owner |
| `connector` | GET | `/connectors/types` | ws:owner |
| `connector` | GET | `/connectors` | ws:owner |
| `connector` | POST | `/connectors` | ws:owner |
| `connector` | GET | `/connectors/{connector_id}` | ws:owner |
| `connector` | PUT | `/connectors/{connector_id}` | ws:owner |
| `connector` | DELETE | `/connectors/{connector_id}/purge` | **admin** |
| `connector` | DELETE | `/connectors/{connector_id}` | ws:owner |
| `connector` | POST | `/connectors/{connector_id}/sync` | ws:owner |
| `connector` | GET | `/connectors/{connector_id}/history` | ws:owner |
| `connector` | POST | `/connectors/{connector_id}/webhook` | public |
| `docs` | GET | `/` | public |
| `docs` | GET | `/{slug}` | public |
| `docs` | GET | `/{slug}/fragments/{fragment_slug}` | public |
| `document` | POST | `/upload` | ws:editor |
| `document` | GET | `/list` | ws:viewer |
| `document` | GET | `/stats` | ws:viewer |
| `document` | POST | `/test` | ws:viewer |
| `document` | POST | `/search-text` | ws:viewer |
| `document` | GET | `/chunks/{chunk_id}/context` | ws:viewer |
| `document` | DELETE | `/clear` | ws:owner |
| `document` | DELETE | `/purge-all` | **admin** |
| `document` | DELETE | `/{doc_id}/purge` | **admin** |
| `document` | DELETE | `/{doc_id}` | ws:editor |
| `feedback` | POST | `/feedback` | ws:viewer |
| `feedback` | GET | `/feedback/stats` | **admin** |
| `gkb` | POST | `/workspaces/{workspace_id}/contribute` | **admin** |
| `gkb` | DELETE | `/workspaces/{workspace_id}/contributions` | ws:owner |
| `gkb` | GET | `/gkb/documents` | **admin** |
| `longterm_memory` | GET | `/` | ws:viewer |
| `longterm_memory` | POST | `/extract` | ws:editor |
| `longterm_memory` | DELETE | `/{memory_id}` | ws:editor |
| `longterm_memory` | DELETE | `/` | ws:owner |
| `mcp` | POST | `/mcp` | ws:viewer |
| `memory` | GET | `/conversations` | ws:viewer |
| `memory` | POST | `/conversations` | ws:editor |
| `memory` | DELETE | `/conversations` | ws:editor |
| `memory` | GET | `/conversations/{conversation_id}` | ws:viewer |
| `memory` | GET | `/conversations/{conversation_id}/export` | ws:viewer |
| `memory` | GET | `/conversations/{conversation_id}/documents` | ws:viewer |
| `memory` | PUT | `/conversations/{conversation_id}/documents` | ws:editor |
| `memory` | PATCH | `/conversations/{conversation_id}` | ws:editor |
| `memory` | DELETE | `/conversations/{conversation_id}/purge` | **admin** |
| `memory` | DELETE | `/conversations/{conversation_id}` | ws:editor |
| `model` | GET | `/` | **admin** |
| `model` | GET | `/active` | **admin** |
| `model` | POST | `/active` | **admin** |
| `model` | POST | `/pull` | **admin** |
| `model` | DELETE | `/delete` | **admin** |
| `model` | POST | `/unload` | **admin** |
| `model` | POST | `/test` | **admin** |
| `oauth` | GET | `/oauth/microsoft/authorize` | authenticated |
| `oauth` | GET | `/oauth/microsoft/callback` | public |
| `oauth` | GET | `/oauth/microsoft/status` | authenticated |
| `oauth` | DELETE | `/oauth/microsoft/disconnect` | authenticated |
| `oauth` | GET | `/oauth/google/authorize` | authenticated |
| `oauth` | GET | `/oauth/google/callback` | public |
| `oauth` | GET | `/oauth/google/status` | authenticated |
| `oauth` | DELETE | `/oauth/google/disconnect` | authenticated |
| `settings` | GET | `/health` | public |
| `settings` | GET | `/metrics` | public |
| `settings` | GET | `/metrics.json` | public |
| `settings` | GET | `/settings/stats` | **admin** |
| `settings` | GET | `/settings/rag` | **admin** |
| `settings` | POST | `/settings/rag` | **admin** |
| `settings` | GET | `/logs` | **admin** |
| `settings` | GET | `/reranker/status` | **admin** |
| `settings` | POST | `/reranker/train` | **admin** |
| `settings` | POST | `/reranker/promote/{version_id}` | **admin** |
| `settings` | POST | `/reranker/rollback/{version_id}` | **admin** |
| `web` | GET | `/favicon.ico` | public |
| `web` | GET | `/` | public |
| `web` | GET | `/chat` | public |
| `web` | GET | `/documents` | public |
| `web` | GET | `/models` | public |
| `web` | GET | `/settings` | public |
| `web` | GET | `/login` | public |
| `web` | GET | `/docs` | public |
| `web` | GET | `/.well-known/security.txt` | public |
| `workspace` | GET | `/workspaces` | authenticated |
| `workspace` | POST | `/workspaces` | authenticated |
| `workspace` | GET | `/workspaces/active` | ws:viewer |
| `workspace` | POST | `/workspaces/switch` | ws:viewer |
| `workspace` | GET | `/workspaces/{workspace_id}` | ws:viewer |
| `workspace` | PUT | `/workspaces/{workspace_id}` | ws:owner |
| `workspace` | DELETE | `/workspaces/{workspace_id}/purge` | **admin** |
| `workspace` | DELETE | `/workspaces/{workspace_id}` | ws:owner |
| `workspace` | GET | `/workspaces/{workspace_id}/members` | ws:viewer |
| `workspace` | POST | `/workspaces/{workspace_id}/members` | ws:owner |
| `workspace` | PUT | `/workspaces/{workspace_id}/members/{user_id}` | ws:owner |
| `workspace` | DELETE | `/workspaces/{workspace_id}/members/{user_id}` | ws:owner |
| `workspace` | GET | `/workspaces/{workspace_id}/presence` | ws:viewer |
| `workspace` | GET | `/workspaces/{workspace_id}/suggestions` | ws:viewer |
| `workspace` | GET | `/workspaces/{workspace_id}/keys` | ws:owner |
| `workspace` | POST | `/workspaces/{workspace_id}/keys` | ws:owner |
| `workspace` | DELETE | `/workspaces/{workspace_id}/keys/{key_id}` | ws:owner |