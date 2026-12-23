# Database Migrations

> Verified against the code at `ff034d1` on 2026-10-03.

LocalChat uses [Alembic](https://alembic.sqlalchemy.org/) for versioned schema migrations.

## How it works

Alembic owns the whole schema: `0001` creates the base tables, and every later table, column,
index, backfill and row-level-security policy is a migration of its own. On every startup
`Database.initialize()` runs `alembic upgrade head`; migrations already applied are skipped.

Roles are the one exception. A PostgreSQL role belongs to the server, not the database, so
`pg_dump` never carries it. Every startup therefore re-creates `localchat_scoped` and its
grants, before the migrations and again after them (`ensure_scoped_role()`).

## Migration files

```
migrations/
  env.py                    Alembic environment — connects via src.config
  script.py.mako            Template for new migration scripts
  versions/
    0001_baseline.py        The base tables; every later file is one change, in order
    ...
```

## Running migrations manually

From the project root:

```bash
# Apply all pending migrations
alembic upgrade head

# Check current version
alembic current

# Show migration history
alembic history --verbose

# Roll back one step (dev only — not for production)
alembic downgrade -1
```

## Writing a new migration

```bash
alembic revision -m "add_foo_column_to_bar"
```

This creates `migrations/versions/<rev>_add_foo_column_to_bar.py`. Fill in the
`upgrade()` and `downgrade()` functions using `op.execute()` with raw SQL or
Alembic's `op.add_column()` helpers.

**Rules:**
- Always use `IF NOT EXISTS` / `IF EXISTS` in DDL — migrations must be idempotent.
  Where Postgres has no such form (`CREATE ROLE`, `CREATE POLICY`), guard it the way
  `0017` does: a `DO` block that checks the catalogue, or `DROP ... IF EXISTS` then `CREATE`.
- Never use destructive DDL in `upgrade()` (no `DROP COLUMN`, `DROP TABLE`).
  Use a follow-up migration after confirming all instances are on the new schema.
- Data backfills belong in the same migration as the column that requires them.
- Update [`file-map.md`](../.claude/rules/file-map.md) when adding a new migration file.

### Getting the revision number right

`revision` / `down_revision` are hand-written in this repo, so a wrong number is
easy to introduce and hard to see. **Read the number from the directory, never from
a doc:**

```bash
ls migrations/versions/          # the only authority on what exists
alembic heads                    # must print exactly one head
```

`file-map.md` is a convenience index and has been out of date before. In August 2026
a backfill migration was numbered from that table while the table was missing two
existing migrations; the new file collided with an existing `0012`.

**Two revisions sharing an id do not fail loudly.** Alembic emits a
`UserWarning: Revision NNNN is present more than once` through Python's `warnings`
module — not the app logger — and then `upgrade head` aborts with:

```
alembic.script.revision.MultipleHeads: Multiple heads are present for given argument 'head'
```

No migration is applied, including every previously pending one, and the app does not
start. Verify a new migration by running it, not by reading it:

```bash
alembic heads                    # exactly one line
alembic upgrade head             # expect "Running upgrade X -> Y"
alembic current                  # expect your new revision
```

Run these before pushing. CI executes the chain:
`tests/integration/test_migrations_apply.py` applies it against a real database in
the required `integration-tests` job, judged by **exit status**, and asserts that a second
run applies nothing. The local check is
the faster way to find a bad revision number, and the only one that finds it before
the push.

## Upgrade path for existing installations

1. Pull the new code.
2. Restart the app — migrations run automatically on startup.

No manual steps required. If a migration fails, the app does not start. If the app cannot connect to the database, migrations
are skipped: the app logs an error and starts in degraded mode, or exits if
`REQUIRE_DATABASE=true`. Fix the DB connection and restart.
