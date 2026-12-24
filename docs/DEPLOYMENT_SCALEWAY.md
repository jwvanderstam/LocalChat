# Deploying LocalChat on Scaleway

How to stand up a short-lived test stack of LocalChat on Scaleway, what it costs, and how to
remove it. The supported way to run LocalChat is Docker Compose: see [DEPLOYMENT.md](DEPLOYMENT.md).

> **Not proven.** The scripts do not yet build a working stack without a manual step:
> `provision.sh` creates a Serverless SQL database, which cannot run LocalChat.
> [Section 10](#10-deploy-step-by-step) has the workaround.

The stack is for one tester at a time and is destroyed after use. What each session did, found
and cost is in [the deployment log](history/DEPLOYMENT_LOG.md). Section numbers in the log refer
to [the longer version of this guide](https://github.com/jwvanderstam/LocalChat/blob/ec1c1389384f5e9544ebc6a1a340a40671f37004/docs/DEPLOYMENT_SCALEWAY.md),
which also holds the measurements behind the choices below.

---

## 1. Before you start

- **Read [the cost kill switch](COST_KILL_SWITCH.md) first.** Scaleway has no spending cap, and
  nothing here deletes itself.
- Install `scw`, sign in with `scw login`, and have Python 3. On Windows, run the scripts in Git Bash.
- **Deploy a fixed image tag, never `latest`,** which moves on every push to `main`. A release
  is `3.9.0`; a commit on `main` is `sha-<commit>`.
- Never run `scw config info` where the output is recorded: it prints your secret key.

---

## 2. The choices, and what would change them

| Choice | Why | What would change it |
|---|---|---|
| At most one container instance | Migrations, connector polling and the scheduler run in the process, and two instances race ([ADR-1](ADR.md)) | Nothing short of a new ADR-1. This is about correctness, not cost |
| At least one instance | It keeps a cold start out of the test | A measured cold start that is acceptable |
| Managed PostgreSQL | It has pgvector, and its user may create the roles that row-level security needs. Serverless SQL allows no roles, so LocalChat cannot run on it | Serverless SQL allowing `CREATE ROLE` |
| No Redis | Off by default, and one instance has no cache to share | Outgrowing the cache in memory |
| Ollama on its own Instance | Serverless Containers have no GPU, and LocalChat speaks Ollama's own API | Leaving the local model, which is a product decision |
| One shared rate limit for all callers | The client address that reaches the app cannot be trusted ([section 7](#7-rate-limiting)) | Anyone outside the test group getting a login |

---

## 3. What each service becomes

| Compose service | On Scaleway | Notes |
|---|---|---|
| `app` | Serverless Container | 3 GB of memory, 1 vCPU, port 5000. Its disk is wiped on restart, which is harmless: uploads are only staged there |
| `db` | Managed PostgreSQL 16, `db-dev-s` | pgvector 0.8.2 |
| `redis` | Left out | The app caches in memory |
| `ollama` | An Instance on a private network | A CPU for embeddings, a GPU for chat |

Nothing in the application changes. The scripts set environment variables and create resources.

**Every Instance goes in zone `fr-par-2`,** the only Paris zone with both the L4 and the larger
L40S GPU. The container and the database belong to the region and have no zone.

---

## 4. The database

- **The connection must be encrypted:** `PG_SSLMODE=require`.
- **The user needs `CREATEROLE`,** because every start creates or updates the roles that enforce
  workspace isolation. The user of a managed database has it. See
  [database identities](OPERATIONS.md#database-identities).
- **pgvector's search setting must survive between transactions.** LocalChat runs
  `SET hnsw.ef_search` once per connection. A connection pooler in transaction mode can lose it,
  and search then finds less without an error. LocalChat reads the setting back and logs a
  warning when it is gone. Behind a pooler, also run `SHOW hnsw.ef_search;` under load: it should
  say 100. See [connection poolers](DEPLOYMENT.md#connection-poolers-and-vector-search).

---

## 5. Ollama

LocalChat knows one Ollama address, for embeddings and chat alike. Without Ollama you can sign
in, but you cannot upload a document, because every document is embedded on the way in.

| Machine | What works | Price |
|---|---|---|
| None | Sign-in, health, administration | €0 |
| CPU Instance, `DEV1-M` | Upload and search. Chat with a 1B model took 24 to 34 seconds to its first word | €0.02 an hour |
| GPU Instance, `L4-1-24G` | Chat, expected but not yet run | €0.79 an hour, about €575 a month if left on |

Prices were read on 15 September 2026. The L4 was scarce that day; a refused order costs nothing.

**Prove the stack on the CPU machine, then add the GPU as a second machine.** The network, the
firewall and the container wiring are the same, so you do not debug them at the GPU's price. Do
not resize the CPU machine: it is the fallback until chat works on the GPU.

---

## 6. The image

The image is about 3 GB and contains CPU-only `torch`, because the container has no GPU. Scaleway
pulls it straight from `ghcr.io`.

- **To see which image runs, ask Scaleway:** `scw container container list`. The version in the
  app names the release, not the build.
- **There is no shell in the container** ([ADR-3](ADR.md)). The logs are the only way to look
  inside. Exit code 139 without a traceback means a system library is missing.
- **The reranker model is not in the image.** It is downloaded on first use, and again after
  every restart.

---

## 7. Rate limiting

LocalChat limits requests per client address. Behind Scaleway it cannot know that address: every
request comes from Scaleway's own. The `X-Forwarded-For` header should carry the caller's, but
Scaleway users report that the edge passes on whatever the caller put in it.

So **leave `TRUSTED_PROXY_IPS` empty.** All callers then share one limit, which was confirmed on a
running stack. It fails on the safe side: a busy user can lock the others out for a while, but
nobody can get around the login limit. `TRUSTED_PROXY_IPS=*` could let anyone do so. If 60
requests a minute per path is too few for the group, raise `RATELIMIT_GENERAL`.

---

## 8. Cost control

**There is no spending cap.** A budget alert is an email that arrives hours late, and it fires
only when spending crosses the line, so set it before you create anything:

```bash
BUDGET_LIMIT=50 ALERT_THRESHOLD=40 bash scripts/scaleway/bootstrap_billing_alert.sh
```

`ALERT_THRESHOLD` is a percentage: this warns at €20. The script creates only what is missing.
It attaches a webhook if you give it one; add an email address with
`scw billing budget-alert-notification create`.

What limits the bill is one container instance, and removing the machines after each session. The
managed database and every Instance bill by the hour, used or not.

---

## 9. Environment variables

`deploy_container.sh` sets all of these. Each update replaces the whole set, so change them
through the script and not in the console.

| Variable | Value |
|---|---|
| `APP_ENV` | `production` |
| `SERVER_PORT`, `UVICORN_WORKERS` | `5000`, `1` |
| `REDIS_ENABLED` | `false` |
| `PG_HOST`, `PG_PORT`, `PG_DB`, `PG_USER`, `PG_SSLMODE` | From the database credential file |
| `OLLAMA_BASE_URL`, `OLLAMA_EMBEDDING_MODEL` | Set when `deploy_embeddings.sh` runs |
| `PG_PASSWORD`, `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY`, `ADMIN_PASSWORD`, `METRICS_TOKEN` | Secrets. Scaleway stores them apart and never shows them again |

**`PG_APP_PASSWORD` is not set yet,** so requests run as the database owner and the log warns
about it.

**Where the secrets are.** The scripts write them to files in `~/.config/scw/` that only you can
read, and never print them. They do pass them to `scw` as arguments, which any other user of the
same machine can see while the command runs. That is acceptable on your own laptop and not on a
shared build server.

---

## 10. Deploy, step by step

Every script can be run again: it finds what exists and creates only what is missing.

**1. Create the project and the database.**

```bash
bash scripts/scaleway/provision.sh
```

This creates the project `localchat-test`, and a Serverless SQL database that LocalChat cannot
use. That one scales to zero and is removed with the rest. Then, by hand:

- Create a Managed PostgreSQL 16 `db-dev-s` in the same project, in the Scaleway console, with
  backups off.
- Write its details to a file that only you can read, with one line each for `PG_HOST`,
  `PG_PORT`, `PG_DB`, `PG_USER`, `PG_PASSWORD` and `PG_SSLMODE=require`.
- Point the next scripts at that file:

```bash
export DEPLOY_DB_ENV=~/.config/scw/localchat-managed-db.env
```

**2. Deploy the application.** Without a tag it deploys the release your checkout declares.

```bash
DEPLOY_IMAGE_TAG=sha-<commit> bash scripts/scaleway/deploy_container.sh
```

A slow first start can show the status `error` for a moment; the script waits for it to pass.

**3. Sign in** as `admin`. The password is in the secrets file; read it in your own terminal:

```bash
grep ADMIN_PASSWORD ~/.config/scw/localchat-deploy.env
```

If the file is lost, tear the stack down and start again. New secrets do not help: the old
password stays in the database, and stored messages cannot be read without the old key.

**4. Add Ollama for upload and search.** The machine accepts no traffic from the internet, so the
model is pulled through LocalChat.

```bash
bash scripts/scaleway/deploy_embeddings.sh
python scripts/scaleway/verify_deployment.py <endpoint> --pull-model qwen3-embedding:0.6b
```

`verify_deployment.py` signs in, uploads a document and finds it again with a question that
shares no words with it. The stack works when every line says `PASS`. Until a chat model is
active, `/api/status` says `ready: false` and a chat request is refused with the reason.

**5. Add a GPU for chat.** This has not been run yet.

```bash
EMB_INSTANCE_NAME=localchat-gpu EMB_TYPE=L4-1-24G \
EMB_IMAGE=ubuntu_noble_gpu_os_13_nvidia bash scripts/scaleway/deploy_embeddings.sh
```

Pull `qwen3-embedding:0.6b` and a chat model such as `llama3.1:8b` through LocalChat, and make the
chat model active on the Models page. It is good enough when the first word comes within five
seconds and the answer uses the document. Then delete the CPU machine.

**6. Tear it down** as described in [the cost kill switch](COST_KILL_SWITCH.md), then add an
entry to [the deployment log](history/DEPLOYMENT_LOG.md).

---

## 11. Not verified yet

A statement about how this stack behaves belongs here until someone has watched it. The next
session with a live stack settles these.

| Open question | How to settle it |
|---|---|
| Does step 5 build a working GPU machine? | Run it. Expect a private address, and the container pointed at it |
| Does Ollama use the GPU on that image? | `nvidia-smi` on the machine shows Ollama holding memory while a model is loaded |
| Can you get into the Ollama machine? | The project has the SSH key `localchat-operator`. Allow port 22 from your own address, sign in as `root`, read `/var/log/cloud-init-output.log`, and remove the rule |
| Why did one Ollama machine never start? | Read that same log before deleting a machine that fails |
| Does `PG_APP_PASSWORD` work on the managed database? | Set it; the log should say that requests run as `localchat_app` |
| How long is a cold start with the 3 GB image? | Deploy with no minimum instance, wait until it stops, and time a request |

---

## 12. Decisions that are open

- Whether to run the GPU session. The recommendation is one machine per session, for about €1.60
  for two hours.
- Whether one shared rate limit stays acceptable once anyone outside the test group has a login.

---

## 13. The landing page

`atospoc.solbyco.nl` describes the deployment while no stack is running. It is static HTML on a
small Instance that stays up, in the organisation's default project, which the kill switch
refuses to touch.

The pages are in `scripts/scaleway/landing/`. `index.html` is written by hand; `build.py`
generates `log.html` from the deployment log and `deploy.html` from the scripts. After a change
to either, rebuild, commit and copy:

```bash
python scripts/scaleway/landing/build.py
scp scripts/scaleway/landing/*.html root@atospoc.solbyco.nl:/var/www/html/
```

**The pages are public, so they hold no resource id, private address, key or endpoint.**
`build.py` replaces those and refuses to write a page in which one is left.

- The certificate renews itself over port 80. Keep that port open, and keep
  `/.well-known/acme-challenge/` reachable if you change the redirect to HTTPS.
- The certificate exists only on that machine, so a rebuilt host needs a new one.
- SSH is open to one address, the operator's. If that changes, update the security group.
- A new Instance accepts all inbound traffic unless you give it a security group of its own.
