# LocalChat — Deployment (Docker Compose)

> Verified against the code, `docker-compose.yml` and the `Dockerfile` at `ff034d1` on
> 2026-10-03. The upgrade notes record specific past releases and are kept as written.

> **Single-node by design.** LocalChat runs as one process for a small team
> (≤ 25 users) — see [ADR-1](ADR.md). `AppState`, metrics, the migration runner,
> connector polling and the reranker's scheduler are all in-process state with no
> cross-instance coordination. Running a second instance does not fail loudly; the
> two silently disagree about the active model, rate limits and cached state.
>
> There is no Helm chart, because it would imply a multi-replica topology the code does not
> support.

## Prerequisites

- Docker Engine 24+ with the Compose plugin
- An NVIDIA GPU with the Container Toolkit for GPU inference (optional — `GPU_BACKEND=cpu` works)
- ~20 GB disk for models, images and Postgres data

## Quick start

```bash
cp .env.example .env         # then edit — see "Required secrets" below
docker compose up -d
docker compose logs -f app   # watch migrations apply and the app come up
```

A healthy boot ends with:

```
INFO - src.app_bootstrap - Alembic migrations applied (or already at head)
INFO - src.app_bootstrap - Application bootstrap complete
INFO:     Uvicorn running on http://0.0.0.0:5000
```

If a migration fails, the app does not start: row-level security is part of the schema, so
serving a half-migrated database could serve it without isolation. The error is in
`docker compose logs app`, and the previous image still runs on the unchanged schema.

## Services

| Service | Purpose | Exposed |
|---|---|---|
| `app` | FastAPI + Uvicorn | `127.0.0.1:5000` |
| `db` | PostgreSQL 16 + pgvector | `127.0.0.1:5432` |
| `redis` | Cache and rate-limit backend | internal |
| `ollama` | Local LLM inference | `127.0.0.1:11434` (`OLLAMA_BIND_PORT`) |

Ports bind to `127.0.0.1` deliberately. Put a TLS proxy in front rather than binding
`0.0.0.0` — see [TLS](#tls) below.

### How services find each other

Inside the stack they use **service names on the `backend` network**, not published ports:
the app reaches Ollama at `http://ollama:11434`, Postgres at `db`, Redis at `redis`.
`docker-compose.yml` sets those in each service's `environment:` block.

**Compose's `environment:` overrides `.env`.** `OLLAMA_BASE_URL`, `PG_HOST` and
`REDIS_HOST` in a `.env` file therefore have no effect on a containerised app — a change
there is silently ignored rather than rejected. To repoint a service, edit
`docker-compose.yml` or supply an override file.

The published ports exist for **the host**, not for the containers:

| Variable | Default | Moves |
|---|---|---|
| `BIND_HOST` | `127.0.0.1` | every published port |
| `BIND_PORT` | `5000` | the app |
| `OLLAMA_BIND_PORT` | `11434` | Ollama |

`ollama` is published so the host-run dev path (`python app.py` against
`docker compose up -d db redis ollama`) can reach it, the same reason `db` is. A fork that
already runs Ollama natively on 11434 sets `OLLAMA_BIND_PORT` rather than editing compose.
The containerised app needs neither the `db` nor the `ollama` port published — unpublish
both and the stack still works; only the host-run path breaks. The app's own port is
different: that is how you reach the UI.

## Required secrets

Set these in `.env` before first start.

| Key | Purpose |
|-----|---------|
| `SECRET_KEY` | Session signing key — 32+ random bytes |
| `JWT_SECRET_KEY` | JWT signing key — 32+ random bytes |
| `ADMIN_PASSWORD` | Initial admin password, at least 16 characters in every `APP_ENV`. Production refuses to boot without it. Elsewhere an empty value means one is generated on the first boot and logged once — authorisation stays on (SEC-1 removed the old empty-password bypass). |
| `PG_PASSWORD` | PostgreSQL password for `PG_USER`, which owns the schema and is used at boot only |
| `PG_APP_PASSWORD` | Password for `localchat_app`, the role every request runs as: not a superuser and owning nothing (S2). Required by compose; see [OPERATIONS.md](OPERATIONS.md#database-identities) |
| `ENCRYPTION_KEY` | Fernet key encrypting messages and memories at rest. Required in production — startup aborts without it. (`TOKEN_ENCRYPTION_KEY` is accepted as a legacy alias.) |
| `METRICS_TOKEN` | Bearer token for the metrics endpoints. **Empty means they are public.** |

Generate keys:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Beyond a single trusted host, keep `.env` out of the image and inject secrets from your
platform's secret store instead.

## Resource limits

Every service carries `deploy.resources.limits` (memory and CPU) in `docker-compose.yml`,
overridable per environment: `OLLAMA_MEM_LIMIT`, `DB_MEM_LIMIT`, `APP_CPU_LIMIT` and so
on. They exist so one runaway model cannot take PostgreSQL down with it. Raise a limit
rather than removing it — see [OPERATIONS.md](OPERATIONS.md) and the OOM entry in
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

Memory *reservations* are deliberately not set: a reservation is a soft floor the kernel
reclaims toward, which would make a service a likelier eviction victim, not a protected one.

## Upgrade

Read the release's **Upgrading** notes in the [CHANGELOG](../CHANGELOG.md) first: some steps
come before the pull.

```bash
git pull
docker compose up -d --build
docker compose logs -f app     # confirm migrations applied
```

Migrations run automatically at startup. Back up first — see [OPERATIONS.md](OPERATIONS.md).

### Upgrading onto the hardened image: fix the volume ownership first

The first rebuild onto the Docker Hardened Images base (#287) puts an existing deployment
into a **restart loop**:

```
PermissionError: [Errno 13] Permission denied: '/app/logs/app.log'
```

The runtime image runs as **uid 65532**, and the `Dockerfile` creates `/app/logs`,
`/app/uploads` and `/app/data` owned by it — the only paths it may write; the source and
the venv belong to root (R-11). But logs and uploads are **named volumes** that may predate it, and a volume keeps the
ownership it was created with — uid 1000 under the pre-hardening image. The image is
correct; the volume predates it.

Docker only seeds a volume from the image on *first* use, so this cannot fix itself, and
`docker-smoke` cannot catch it — CI always starts with fresh volumes. It only ever surfaces
on a real upgrade.

Stop the app and re-own both volumes (data is untouched — this changes ownership, nothing
else). Substitute your compose project name if it is not `localchat`:

```bash
docker compose stop app
for v in localchat_app_logs localchat_app_uploads; do
  docker run --rm -v "$v":/v alpine chown -R 65532:65532 /v
done
docker compose up -d
```

A helper container is needed because the runtime image has no shell to run `chown` in.
Check the result with `docker run --rm -v localchat_app_logs:/v alpine stat -c '%u:%g' /v`
— it must report `65532:65532`.

### Upgrading past SEC-4: `ENCRYPTION_KEY` is now required

`docker compose up` will stop with `ENCRYPTION_KEY must be set` if your `.env` has no key.
That is deliberate — without one, message content and long-term memories were
being written to Postgres in plain text, signalled only by a single log line. Generate a key
and add it to `.env`:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**No data migration is needed.** Values written before you set a key are read back unchanged
— `decrypt()` returns anything it cannot decrypt as-is — while new writes are encrypted. Keep
the key: losing it makes everything written after this point unreadable.

### Upgrading to the Qwen3 embedding model

Make [a backup](OPERATIONS.md) first: a [rollback](#rollback) needs it. Then install the model, or
chat and ingest refuse until it is there:

```bash
docker compose exec ollama ollama pull qwen3-embedding:0.6b
```

At the first start LocalChat embeds every stored document and memory again, in the background.
The status bar shows the progress. Until it is done, answers can miss passages it has not
reached. Afterwards search is slower until PostgreSQL has cleaned up the old vectors, which
[`VACUUM`](OPERATIONS.md#vacuum-and-analyse-postgresql) does at once.

`OLLAMA_EMBEDDING_MODEL` in `.env` decides the model. An `.env` copied from an earlier example
names `nomic-embed-text:latest` and keeps it: remove that line to switch, or leave it in to stay.
The documents are embedded once more either way, because earlier versions did not record which
model made a vector.

## Rollback

```bash
git checkout <previous-tag>
docker compose up -d --build
```

Schema migrations are additive (`ADD COLUMN IF NOT EXISTS`), so an older application
runs against a newer schema and logs a warning that it is newer. **One exception:** a version
from before migration `0025` does not check which embedding model made a vector. Rolling back
past it after the documents were embedded again makes search return nonsense without an error;
restore the backup from before the upgrade instead, which loses whatever was added since. Alembic `downgrade` is **not** part of the supported
path — see [MIGRATIONS.md](MIGRATIONS.md).

## The application image

The `app` image is a two-stage build on **Docker Hardened Images**
(`dhi.io/python:3.12-dev` builds, `dhi.io/python:3.12` runs), both pinned by digest.
Adopted in #287; the decision and its revisit condition are [ADR-3](ADR.md).

What that means when you operate it:

| Property | Consequence |
|---|---|
| Runs as **uid 65532**, nonroot, no `/etc/passwd` entry | `docker exec ... whoami` fails; refer to the user numerically. Mounted volumes must be writable by 65532 — a volume created by an older image keeps its old ownership and puts the app in a restart loop, see [the upgrade note](#upgrading-onto-the-hardened-image-fix-the-volume-ownership-first). |
| **No shell** | `docker exec <container> sh` does not work. There is nothing to `exec` into. Debug with `--entrypoint python`, or read the logs. |
| **No package manager** | You cannot `apt-get install` a missing library into a running container. A missing native library shows up as **SIGSEGV on import** — exit 139, no traceback. |
| `CMD` and `HEALTHCHECK` are exec form | No shell means no `${VAR:-default}`. `docker-entrypoint.py` expands `SERVER_HOST`, `SERVER_PORT`, `UVICORN_WORKERS` and `UVICORN_TIMEOUT`, then `exec`s uvicorn so it stays PID 1 and still receives signals. |
| **CPU-only torch** | The image is about 3 GB; PyPI's CUDA torch would triple that. The `app` container never has a GPU, because Ollama owns it. The one torch consumer, the cross-encoder reranker, runs on CPU either way. `docker-smoke` asserts `torch.version.cuda is None`. |

**Debugging without a shell:**

```bash
# Run any Python in the image
docker compose run --rm --entrypoint python app -c "import psycopg; print(psycopg.__version__)"

# Health, as the container's own HEALTHCHECK runs it
docker compose run --rm --entrypoint python app docker-entrypoint.py --healthcheck

# Logs are the primary instrument; compose sets LOG_FORMAT=json
docker compose logs -f app
```

**The CI gate.** `docker-smoke` in `.github/workflows/tests.yml` builds this image on
every PR and asserts the invariants above, then boots it against Postgres and requires
`/api/health`. It exists because the failure mode is silent: the image builds and
publishes cleanly, then the container dies on start. See LESSONS_LEARNED Ch. 17.

### Verifying a published image

Every image `docker-publish.yml` pushes to `ghcr.io/jwvanderstam/localchat`, from `main` or a
`v*` tag, is signed with cosign (keyless, through GitHub's OIDC identity) and carries two
attestations: an SPDX SBOM made by syft, and SLSA build provenance. All three name the
image's digest, not a tag. Verify before you deploy a pulled image:

```bash
IMAGE=ghcr.io/jwvanderstam/localchat:3.9.0

# The signature: made by this repository's publish workflow, on main or a release tag
cosign verify "$IMAGE" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/jwvanderstam/LocalChat/\.github/workflows/docker-publish\.yml@refs/(heads/main|tags/v.+)$'

# Build provenance: which commit and workflow run produced this digest
gh attestation verify "oci://$IMAGE" --repo jwvanderstam/LocalChat

# The SBOM, verified the same way
gh attestation verify "oci://$IMAGE" --repo jwvanderstam/LocalChat \
  --predicate-type https://spdx.dev/Document/v2.3
```

A failed verification means the image did not come from this repository's workflow; do not
run it. Images published before the release that added signing carry no signature;
the CHANGELOG names that release. Building locally with `docker compose build` produces an unsigned image, which is
expected.

## Security checklist

Before exposing LocalChat beyond localhost:

| Item | Env var | Requirement |
|------|---------|-------------|
| Admin password | `ADMIN_PASSWORD` | **Non-empty and at least 16 characters**, and never the placeholder — the boot refuses either. |
| JWT secret | `JWT_SECRET_KEY` | 32+ random bytes. Never the placeholder. |
| Session secret | `SECRET_KEY` | 32+ random bytes. |
| Metrics endpoints | `METRICS_TOKEN` | Set it, or `/api/metrics` and `/api/metrics.json` are public. |
| CORS origins | `CORS_ORIGINS` | Specific domains; never `*`. |
| Field encryption | `ENCRYPTION_KEY` | Required in production; `validate_secrets()` aborts the boot if it is missing or malformed. Covers messages and memories — not document text, see SECURITY.md. |
| TLS | — | Terminate at a proxy; see below. |
| Container user | — | Runs as uid 65532 by default. Do not override with `user: root` in compose. |
| Image provenance | — | Base images are digest-pinned. A bare tag makes the CVE posture unverifiable later. Verify a pulled image's signature and attestations first; see [Verifying a published image](#verifying-a-published-image). |

Which routes require which role is documented in [PERMISSIONS.md](PERMISSIONS.md).

## TLS

Add an Nginx termination proxy with the override file:

```bash
docker compose -f docker-compose.yml -f docker-compose.nginx.yml up -d
```

The override adds an `nginx:alpine` service that listens on 443, terminates TLS and
proxies to the app on port 5000. Mount your certificate and key into the container and
replace the `server_name`, `ssl_certificate` and `ssl_certificate_key` placeholders in
`nginx/nginx.conf`.

The override also sets `TRUSTED_PROXY_IPS`, which is what lets the app read the real
client address out of the `X-Forwarded-For` header nginx sets. Without it every request
appears to come from the nginx container and all callers share one rate-limit bucket —
see [CONFIGURATION.md](CONFIGURATION.md#rate-limiting-behind-a-reverse-proxy). If you
front the app with a different proxy, set that variable yourself.

> **It names the proxy's subnet, and it must not be `*`.** Until September 2026 the
> override shipped `TRUSTED_PROXY_IPS: "*"` while nginx set the header with
> `$proxy_add_x_forwarded_for`. That combination is a bypass: `*` makes uvicorn trust
> every peer and take the **leftmost** entry, and `$proxy_add_x_forwarded_for` *appends*
> to whatever the caller sent — so a request arriving with its own `X-Forwarded-For`
> chose its own rate-limit key, and login brute force was unthrottled on the one path
> that faces the internet.
>
> Both halves are fixed and each stands alone: nginx now sends `$remote_addr`, replacing
> anything the caller supplied, and the overlay pins the `frontend` network to
> `172.31.240.0/24` and trusts only that. **Fronting this nginx with another proxy
> (a CDN, a cloud load balancer) reverses the first half** — restore
> `$proxy_add_x_forwarded_for` and add that proxy's address to `TRUSTED_PROXY_IPS`, or
> the client address you rate-limit on becomes the CDN's.
>
> The same change puts `nginx` on the `frontend` network. It had no `networks:` key, so
> it joined the implicit `default` one while the app is on `frontend`/`backend` —
> `proxy_pass http://app:5000` could not resolve, and the overlay never reached the
> application at all.

## The recommended production topology

One node, one app instance, everything but the proxy on loopback.

```mermaid
flowchart LR
    U["Users"] -->|"HTTPS 443"| N["nginx<br/>TLS termination<br/>docker-compose.nginx.yml"]

    subgraph host["One host — everything below binds to 127.0.0.1"]
        N -->|"backend network"| A["app<br/>uid 65532, no shell<br/>UVICORN_WORKERS=1"]
        A --> D[("db<br/>Postgres 16 + pgvector")]
        A --> R[("redis<br/>cache, rate limits")]
        A --> O["ollama<br/>holds the GPU"]
    end

    style host fill:transparent,stroke-dasharray: 4 4
```

**Why it is shaped this way**

| Choice | Reason |
|---|---|
| `BIND_HOST=127.0.0.1` (the default) on every service | Nothing but the proxy is reachable off the host. This does more for the security posture than any application setting. |
| One app instance, `UVICORN_WORKERS=1` | `AppState`, the metrics collector, the Alembic runner, connector polling and the reranker's scheduler are all in-process with no cross-instance coordination. At two instances they race or silently diverge — see ADR-1 and the accepted-debt list in ROADMAP.md. |
| TLS at the proxy, not in the app | The app speaks plain HTTP to the proxy over the compose network. `TRUSTED_PROXY_IPS` is what lets it read the real client address, without which every caller shares one rate-limit bucket. |
| The GPU goes to `ollama`, not `app` | Inference is the only GPU workload. The app's reranker runs on CPU. |
| `METRICS_TOKEN` set | Unset, `/api/metrics` answers anyone who can reach the port. |

**Before you call it production**

```bash
# nothing on 0.0.0.0 — every published port should show 127.0.0.1
docker compose ps --format 'table {{.Service}}\t{{.Ports}}'

# the metrics endpoint must not answer without a token
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5000/api/metrics   # expect 403
# 200 here means METRICS_TOKEN is unset — the app warns about it at boot too

# an unauthenticated API call must be refused
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5000/api/documents/list  # expect 401

# and a backup must actually exist, not merely be documented
ls -lh /path/to/your/backups | tail -3
```

The restore procedure those backups rely on is proven on every CI run
(`restore-proof`); the backups themselves are a cron job you have to create — see
[OPERATIONS.md](OPERATIONS.md). A proven restore and no backups is a strange place to
stand.
## Connection poolers and vector search

The pool sets `hnsw.ef_search = 100` once per physical connection, and the
installation-wide queries (`ALL_WORKSPACES`: admin views, the sync worker) rely on it
persisting. Workspace-scoped retrieval does not: since row-level security (#407) each
scoped transaction sets `hnsw.ef_search = 400` and `hnsw.iterative_scan` with `SET LOCAL`,
which a pooler cannot strip. What follows applies to the unscoped paths. A
**transaction-pooling** proxy — pgbouncer in
`transaction` mode, or a managed Postgres that fronts you with one — resets or reassigns
session state between transactions, so the setting is gone by the first real query.

Nothing fails when that happens. HNSW search runs at the server default (40 instead of
100), retrieval recall drops, and there is no error anywhere: answers just get quietly
worse. Verified against pgbouncer in transaction mode with `server_reset_query_always=1`,
where every query saw 40 while the application reported itself healthy.

The app now reads the setting back in a separate transaction at connection time and logs
one warning if it did not survive:

```
hnsw.ef_search did not survive a transaction boundary (set to 100, reads back as '40')
```

**If you see that line**, put the app in front of the database directly, or switch the
pooler to `session` mode. The compose stack connects straight to `db`, so it does not
apply there — it applies to managed Postgres, which is why it matters for the
[Scaleway target](DEPLOYMENT_SCALEWAY.md).

**One thing this check cannot see.** pgbouncer in transaction mode does not reset by
default; it *leaks* session state between clients instead. The setting then survives on
whichever server connection happens to carry it and is absent on the others, so a
read-back at connection time can pass by luck while later queries still degrade. The
warning is a positive signal, not a clean bill of health. Behind any pooler, confirm with
`SHOW hnsw.ef_search;` on a live connection under load.

## Uninstall

```bash
docker compose down            # keeps volumes
docker compose down -v         # deletes Postgres data, uploads and pulled models
```
