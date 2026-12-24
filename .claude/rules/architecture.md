# Architecture Rules

## Route blueprints

Handlers in `src/routes_fastapi/` do exactly these things:
1. Parse and validate the request (Pydantic model from `src/models.py`)
2. Authorise the caller: `authorise()` from `_authz.py` for a workspace-scoped route, or the admin dependency
3. Call a service, requested with `Depends(...)` from `_services.py`, passing the scope from `get_scope(request)`
4. Return the response

A refusal is raised, not returned: `authorise()`, `read_body()` and the services raise `ServiceError`, and `answer_errors()` in `_errors.py` answers it, and any other failure with a logged 500. A handler catches only what it can do something about.

No SQL, no LLM calls, no business logic inside route functions, and no database: a ratchet holds route-level database access at zero. The yes-or-no on access stays in the route; the service decides only what depends on the caller beyond that (ADR-7).

## Database access

- All SQL lives in `src/db/`, in one repository class per aggregate (`UsersRepository`, `DocumentsRepository`, …) held as an attribute of `Database`: `db.users`, `db.tokens`, `db.workspaces`, `db.members`, `db.api_keys`, `db.documents`, `db.conversations`, `db.memories`, `db.connectors`, `db.feedback`, `db.annotations`, `db.contributions`. Repositories carry no business rules.
- Never write raw SQL in routes, services, or tools.
- The `Database` class in `src/db/__init__.py` is the connection pool holding the repositories; a new aggregate is a new repository attribute (ADR-7).
- A route reaches the database only through a service, requested with `Depends(...)` from `src/routes_fastapi/_services.py`; it never reads `app.state.db`.

## Workspace scope

Row-level security is forced on the ten workspace tables (ADR-5, migration `0023`), so the database answers only what a transaction's scope admits.

- Every repository method that touches one of those tables takes `scope=` and opens its connection with `get_connection(scope=...)`. A ratchet holds unscoped methods at zero.
- The scope is the workspace the route authorised, from `get_scope(request)`. A repository never picks it.
- `ALL_WORKSPACES` is for installation-wide paths only, such as admin totals and the sync worker. Every use needs a reason that holds for every caller who can reach it, recorded in `tests/unit/test_all_workspaces_has_a_reason.py`, which fails without one. A workspace user must never reach such a path.
- An id that arrives in a body or a header is looked up in the caller's scope before it is used, just like an id in the path. A miss is a 404.
- A schema change is an Alembic migration in `migrations/versions/` — a new column, index, table, backfill or policy. The base tables are `0001`; nothing outside Alembic creates one. See [docs/MIGRATIONS.md](../../docs/MIGRATIONS.md).
- Migrations are additive: `CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`. A destructive one is a decision of its own; `0026` is the only one.

## Configuration

- All tunables, thresholds, timeouts, and service URLs live in `src/config.py` as constants loaded from `.env`.
- Never call `os.environ` or `os.getenv` outside `src/config.py`. If a new setting is needed, add it there.
- Never hardcode values that differ between environments.

## Input validation

- Every external request goes through a Pydantic model defined in `src/models.py`. A handler reads its body with `read_body()` from `_body.py`, after its guard; it never calls `request.json()`.
- Validate once at the boundary. Inside the service layer, trust the data — no re-validation.
- `src/utils/sanitization.py` handles HTML/injection cleaning. Call it after Pydantic validation, not before.

## SSE streams

- Wrap `async def _generate()` in `try/finally` to handle client disconnect — FastAPI silently drops broken generators.
- Always yield a flush after each event; don't batch silently.
- Never let an unhandled exception silently break a stream. Yield an `error` event, then stop cleanly.
- Don't hold a DB connection open across the full stream lifetime. Fetch data upfront, stream the output.

## Singletons

`ollama_client` and `connector_registry` are module-level instances, created at import in their own modules. Import the instance and don't construct another. `create_app()` also puts `ollama_client` on `app.state`; `bootstrap_app()` does their startup I/O.

## Adding a new feature

Checklist:
- New Pydantic models in `src/models.py`
- New DB operations in the aggregate's repository in `src/db/`, each taking `scope=`; the rules in its service in `src/services/`
- New route in `src/routes_fastapi/` — thin handler only
- Router registered in `src/app_fastapi.py`
- Unit tests for business logic, integration test for the endpoint
- Update [file-map.md](file-map.md) with new modules
