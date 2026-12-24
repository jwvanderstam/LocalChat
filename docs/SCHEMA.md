# Database Schema

PostgreSQL 16+ with the [pgvector](https://github.com/pgvector/pgvector) extension.

> Verified against a fresh database migrated to head (`0020`) at `83f1c00` on 2026-10-23:
> every table, column, index, `ON DELETE` action and row-level-security policy below was read
> back from `information_schema`/`pg_catalog`, not from the code.

---

## Entity-Relationship Diagram

The diagram shows relationships and each table's key columns. [Tables](#tables) below is the
complete column reference.

```mermaid
erDiagram
    documents {
        int     id           PK
        string  filename
        string  content
        json    metadata
        string  content_hash
        string  doc_type
        boolean local_only
        uuid    workspace_id FK
        timestamp created_at
    }
    document_chunks {
        int       id          PK
        int       document_id FK
        string    chunk_text
        int       chunk_index
        vector    embedding
        json      metadata
        timestamp created_at
    }
    chunk_stats {
        int       chunk_id                PK
        int       retrieved_count
        int       positive_feedback_count
        int       negative_feedback_count
        timestamp last_retrieved_at
    }
    entities {
        uuid   id        PK
        string name
        string type
        int    doc_count
    }
    entity_relations {
        uuid   source_id PK
        uuid   target_id PK
        int    doc_id    FK
        int    chunk_id  PK
        string relation
        float  weight
    }
    conversations {
        uuid      id                  PK
        string    title
        json      document_ids
        uuid      workspace_id        FK
        timestamp created_at
        timestamp updated_at
        timestamp memory_extracted_at
    }
    conversation_messages {
        int       id              PK
        uuid      conversation_id FK
        string    role
        string    content
        json      plan_json
        timestamp created_at
    }
    memories {
        uuid      id           PK
        string    content
        vector    embedding
        uuid      source_conv  FK
        string    memory_type
        float     confidence
        uuid      workspace_id FK
        timestamp created_at
        timestamp last_used
        int       use_count
    }
    workspaces {
        uuid   id            PK
        string name
        string description
        string system_prompt
        string model_class
        timestamp created_at
    }
    users {
        uuid    id              PK
        string  username
        string  email
        string  hashed_password
        boolean is_active
        string  role
        timestamp created_at
    }
    workspace_members {
        uuid  workspace_id PK
        uuid  user_id      PK
        string role
        timestamp created_at
    }
    answer_feedback {
        uuid    id              PK
        int     message_id      FK
        uuid    conversation_id FK
        int     rating
        string  feedback_type
        uuid    workspace_id    FK
        timestamp created_at
    }
    connectors {
        uuid    id             PK
        uuid    workspace_id   FK
        string  connector_type
        string  display_name
        json    config
        boolean enabled
        int     sync_interval
        timestamp last_sync_at
        string  last_error
        timestamp created_at
    }
    connector_sync_log {
        int   id           PK
        uuid  connector_id FK
        timestamp started_at
        timestamp finished_at
        int   files_added
        int   files_updated
        int   files_deleted
        string error
    }
    reranker_versions {
        uuid    id         PK
        timestamp trained_at
        string  base_model
        float   ndcg_before
        float   ndcg_after
        int     pair_count
        string  model_path
        boolean active
    }
    oauth_tokens {
        uuid   id            PK
        uuid   user_id       FK
        string provider
        string access_token
        string refresh_token
        timestamp expires_at
        timestamp created_at
        timestamp updated_at
    }

    annotations {
        uuid   id              PK
        int    chunk_id        FK
        uuid   conversation_id FK
        uuid   user_id         FK
        string text
        timestamp created_at
        timestamp deleted_at
        uuid   deleted_by      FK
    }

    workspace_api_keys {
        uuid   id           PK
        uuid   workspace_id FK
        string name
        string key_prefix
        string key_hash
        string role
        timestamp created_at
        uuid   created_by   FK
        timestamp last_used_at
        timestamp revoked_at
        uuid   revoked_by   FK
    }

    revoked_tokens {
        uuid   jti        PK
        timestamp expires_at
    }

    documents             ||--o{ document_chunks       : "has"
    documents             ||--o{ entity_relations      : "doc_id"
    document_chunks       ||--|| chunk_stats           : "stats"
    document_chunks       ||--o{ entity_relations      : "chunk_id"
    entities              ||--o{ entity_relations      : "source"
    entities              ||--o{ entity_relations      : "target"
    conversations         ||--o{ conversation_messages : "has"
    conversations         ||--o{ memories              : "source_conv"
    workspaces            ||--o{ documents             : "scoped"
    workspaces            ||--o{ conversations         : "scoped"
    workspaces            ||--o{ memories              : "scoped"
    workspaces            ||--o{ answer_feedback       : "scoped"
    workspaces            ||--o{ connectors            : "has"
    workspaces            ||--o{ workspace_members     : "has"
    users                 ||--o{ workspace_members     : "member"
    users                 ||--o{ oauth_tokens          : "has"
    connectors            ||--o{ connector_sync_log    : "log"
    conversation_messages ||--o{ answer_feedback       : "rated"
    document_chunks       ||--o{ annotations           : "annotated"
    conversations         ||--o{ annotations           : "in"
    users                 ||--o{ annotations           : "author"
    workspaces            ||--o{ workspace_api_keys    : "scoped"
    users                 ||--o{ workspace_api_keys    : "created"
```

---

## Tables

### `documents`

Stores the original documents ingested into the system.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `SERIAL` | Primary key |
| `filename` | `VARCHAR(255)` | Sanitised original filename |
| `content` | `TEXT` | Full extracted text (may be NULL for image-only docs) |
| `metadata` | `JSONB` | Document-level metadata (file size, mime type, etc.) |
| `content_hash` | `VARCHAR(64)` | SHA-256 of file content; used for deduplication |
| `doc_type` | `VARCHAR(20)` | Detected document type (e.g. `pdf`, `docx`) |
| `chunker_version` | `VARCHAR(50)` | Chunker version used at ingest time |
| `local_only` | `BOOLEAN` | **Unused since the cloud fallback was removed (DEL-3, 2026-11-30):** nothing writes or reads it, and it stays because migrations are additive. It kept a document's text from reaching the fallback |
| `workspace_id` | `UUID` | FK → `workspaces.id` (SET NULL on delete) |
| `language` | `VARCHAR(10)` | ISO 639-1 code detected at ingest (`langdetect`); `NULL` when undetected |
| `last_ingested_at` | `TIMESTAMPTZ` | Last (re-)ingest; the connector worker's staleness check reads it |
| `source_id` | `VARCHAR` | The connector a document came from; `NULL` for an upload. Indexed |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (Clark-Wilson CW-1); `NULL` = live |
| `deleted_by` | `UUID` | FK → `users.id`; who triggered the retirement |
| `contributed_at` | `TIMESTAMPTZ` | GKB-1: when the document was contributed to the global tier; `NULL` for every workspace document |
| `contributed_by` | `UUID` | FK → `users.id`; who contributed it |
| `archived_at` | `TIMESTAMPTZ` | GKB-1: a contribution retired from the global tier; `NULL` = live |
| `archived_by` | `UUID` | FK → `users.id`; who archived it (GKB-2, migration 0020) |
| `source_project_id` | `UUID` | FK → `workspaces.id` (SET NULL on delete); the workspace it was contributed from |
| `outcome` | `VARCHAR(32)` | Contribution envelope: the project's outcome |
| `sector` | `VARCHAR(128)` | Contribution envelope: the project's sector |
| `created_at` | `TIMESTAMP` | Ingestion timestamp (UTC) |

One live row per `(filename, workspace_id)` is enforced by
`documents_filename_workspace_uidx`, a partial unique index on
`(filename, COALESCE(workspace_id, <sentinel-uuid>))  WHERE deleted_at IS NULL AND contributed_at IS NULL`
— re-ingesting a changed file updates the existing row in place rather than
inserting a new one, so the document `id` (and anything that cites it)
never changes across a content update.

**The global tier (GKB-1, migration 0019).** A document is global knowledge when
`workspace_id IS NULL AND contributed_at IS NOT NULL AND archived_at IS NULL`. A NULL
workspace alone is not the marker: `workspace_id` is `ON DELETE SET NULL`, so a purged
workspace's retired documents have one too. The CHECK `documents_contributed_is_global`
forbids a contributed document that still has a workspace, and `documents_global_idx` is a
partial index on the marker. Row-level security lets any scoped transaction *read* the
tier (`localchat_global_read`, `FOR SELECT`, on `documents` and `document_chunks`); writes
still need 0017's `workspace_id = scope`, so no workspace can change it.

**Contributions (GKB-2, migration 0020).** A live contribution is unique per
`(filename, source_project_id)` — `documents_contribution_filename_uidx` — so two projects
can each contribute `retro.md`, and re-contributing from the same project updates the
global row in place. The key is the project's id, not its name, so a renamed workspace
still updates its own contribution. Contributing copies the document and its live chunks,
embeddings included, on an unscoped connection: RLS refuses a scoped write of a global row.

### `document_chunks`

Each document is split into overlapping text chunks. Embeddings live here.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `SERIAL` | Primary key |
| `document_id` | `INTEGER` | FK → `documents.id` (CASCADE DELETE) |
| `chunk_text` | `TEXT` | Raw chunk content |
| `chunk_index` | `INTEGER` | 0-based position within the document |
| `embedding` | `vector(768)` | Embedding of the chunk; NULL until generated |
| `embedding_model` | `TEXT` | The model that made `embedding`; NULL for one from before the column. Search reads only vectors of the configured model |
| `chunk_tsv` | `tsvector` | `GENERATED ALWAYS AS (to_tsvector('simple', chunk_text)) STORED` — feeds the independent lexical retrieval arm |
| `metadata` | `JSONB` | Chunk-level metadata: `page_number`, `section_title`, `has_table` |
| `deleted_at` | `TIMESTAMPTZ` | Per-chunk retirement — set when a document is re-ingested with changed content, so the old chunk set is excluded from retrieval while the row (and any citation to it) is kept |
| `created_at` | `TIMESTAMP` | Chunking timestamp (UTC) |

### `chunk_stats`

Running retrieval and feedback counters per chunk. One row per chunk (1-to-1 with `document_chunks`).

| Column | Type | Notes |
|--------|------|-------|
| `chunk_id` | `INTEGER` | PK + FK → `document_chunks.id` (CASCADE DELETE) |
| `retrieved_count` | `INTEGER` | Number of times included in retrieval results |
| `positive_feedback_count` | `INTEGER` | Thumbs-up feedback count |
| `negative_feedback_count` | `INTEGER` | Thumbs-down feedback count |
| `last_retrieved_at` | `TIMESTAMPTZ` | Most recent retrieval timestamp |

### `entities`

Named entities extracted by GraphRAG from ingested documents. **Unused since GraphRAG was removed (2026-11-27):** nothing writes or reads it, and it stays because migrations are additive.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `name` | `TEXT` | Entity surface form (e.g. `"PostgreSQL"`) |
| `type` | `VARCHAR(50)` | Entity class (e.g. `"ORG"`, `"PERSON"`) |
| `doc_count` | `INTEGER` | Number of documents containing this entity |

`UNIQUE(name, type)` — each entity surface+type combination is stored once.

### `entity_relations`

Co-occurrence relationships between entities, anchored to specific chunks. Unused since 2026-11-27, like `entities`.

| Column | Type | Notes |
|--------|------|-------|
| `source_id` | `UUID` | FK → `entities.id` (CASCADE DELETE) |
| `target_id` | `UUID` | FK → `entities.id` (CASCADE DELETE) |
| `doc_id` | `INTEGER` | FK → `documents.id` (CASCADE DELETE) |
| `chunk_id` | `INTEGER` | FK → `document_chunks.id` (CASCADE DELETE) |
| `relation` | `VARCHAR(50)` | Relation type; default `"mentioned_with"` |
| `weight` | `FLOAT` | Co-occurrence strength; default `1.0` |

Primary key is `(source_id, target_id, chunk_id)`.

### `conversations`

One row per chat session.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key (client-generated) |
| `title` | `VARCHAR(255)` | Auto-generated or user-set title |
| `document_ids` | `JSONB` | Array of filenames to restrict RAG retrieval to (default `[]` = all documents) |
| `workspace_id` | `UUID` | FK → `workspaces.id` (SET NULL on delete) |
| `created_at` | `TIMESTAMP` | Session start (UTC) |
| `updated_at` | `TIMESTAMP` | Last message timestamp (UTC) |
| `memory_extracted_at` | `TIMESTAMP` | When long-term memory was last extracted for this session |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (Clark-Wilson, migration `0006`); `NULL` = live |
| `deleted_by` | `UUID` | FK → `users.id`; who retired it |

### `conversation_messages`

Individual turns within a conversation.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `SERIAL` | Primary key |
| `conversation_id` | `UUID` | FK → `conversations.id` (CASCADE DELETE) |
| `role` | `VARCHAR(20)` | `"user"` or `"assistant"` |
| `content` | `TEXT` | Message text |
| `plan_json` | `JSONB` | Query-planner plan attached to the message (nullable) |
| `created_at` | `TIMESTAMP` | Message timestamp (UTC) |

### `memories`

Long-term facts extracted from conversations for persistent context.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `content` | `TEXT` | Extracted fact or summary |
| `embedding` | `vector(768)` | Embedding for similarity retrieval |
| `embedding_model` | `TEXT` | The model that made `embedding`, as on `document_chunks` |
| `source_conv` | `UUID` | FK → `conversations.id` (SET NULL on delete) |
| `memory_type` | `VARCHAR(20)` | `"fact"` or other classification |
| `confidence` | `FLOAT` | Extraction confidence score |
| `workspace_id` | `UUID` | FK → `workspaces.id` (SET NULL on delete) |
| `created_at` | `TIMESTAMP` | Extraction timestamp |
| `last_used` | `TIMESTAMP` | Last time this memory was surfaced |
| `use_count` | `INTEGER` | Number of times surfaced |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (Clark-Wilson, migration `0009`); `NULL` = live |
| `deleted_by` | `UUID` | FK → `users.id`; who retired it |

### `workspaces`

Logical containers scoping documents, conversations, and memories.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `name` | `TEXT` | Display name |
| `description` | `TEXT` | Optional description |
| `system_prompt` | `TEXT` | Workspace-level system prompt override |
| `model_class` | `TEXT` | Default model class for this workspace |
| `created_at` | `TIMESTAMPTZ` | Creation timestamp |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (Clark-Wilson, migration `0008`); `NULL` = live |
| `deleted_by` | `UUID` | FK → `users.id`; who retired it |

A `Default` workspace is auto-created on first startup.

### `users`

Application user accounts.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `username` | `TEXT` | Unique login name |
| `email` | `TEXT` | Optional unique email address |
| `hashed_password` | `TEXT` | Werkzeug PBKDF2 hash |
| `is_active` | `BOOLEAN` | `false` = account disabled |
| `role` | `TEXT` | Global role: `"admin"` or `"user"` |
| `created_at` | `TIMESTAMPTZ` | Account creation timestamp |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (Clark-Wilson, migration `0007`); `NULL` = live |
| `deleted_by` | `UUID` | FK → `users.id`; who retired it |
| `tokens_valid_after` | `TIMESTAMPTZ` | Set by a password change (migration `0024`); a token issued before it is refused. `NULL` = no change yet |

The initial admin user is seeded from `ADMIN_USERNAME` / `ADMIN_PASSWORD` env vars on first startup.

### `workspace_members`

Many-to-many join between users and workspaces with a per-membership role.

| Column | Type | Notes |
|--------|------|-------|
| `workspace_id` | `UUID` | PK + FK → `workspaces.id` (CASCADE DELETE) |
| `user_id` | `UUID` | PK + FK → `users.id` (CASCADE DELETE) |
| `role` | `TEXT` | `"owner"`, `"editor"`, or `"viewer"` |
| `created_at` | `TIMESTAMPTZ` | Membership grant timestamp |

Role hierarchy: `owner > editor > viewer`. Endpoint guards enforce the minimum required role.

### `answer_feedback`

User thumbs-up / thumbs-down ratings on assistant responses.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `message_id` | `INTEGER` | FK → `conversation_messages.id` (SET NULL on delete) |
| `conversation_id` | `UUID` | FK → `conversations.id` (SET NULL on delete) |
| `rating` | `SMALLINT` | `1` = positive, `-1` = negative |
| `feedback_type` | `TEXT` | Default `"answer_quality"` |
| `correct_doc_ids` | `TEXT[]` | IDs of documents the user indicated were relevant |
| `workspace_id` | `UUID` | FK → `workspaces.id` (SET NULL on delete) |
| `created_at` | `TIMESTAMPTZ` | Feedback timestamp |

### `connectors`

Configured live-sync connectors (local folder, webhook).

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `workspace_id` | `UUID` | FK → `workspaces.id` (CASCADE DELETE) |
| `connector_type` | `TEXT` | Registered type key, e.g. `"local_folder"`, `"webhook"` |
| `display_name` | `TEXT` | Human-readable label |
| `config` | `JSONB` | Connector-specific configuration |
| `enabled` | `BOOLEAN` | `false` = skip on sync passes |
| `sync_interval` | `INT` | Polling interval in seconds (default 900) |
| `last_sync_at` | `TIMESTAMPTZ` | Timestamp of last successful sync |
| `last_error` | `TEXT` | Last error message, if any |
| `created_at` | `TIMESTAMPTZ` | Connector creation timestamp |
| `created_by` | `UUID` | FK → `users.id`; the user on whose authority it publishes (migration `0016`) |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (Clark-Wilson, migration `0011`); `NULL` = live |
| `deleted_by` | `UUID` | FK → `users.id`; who retired it |

### `connector_sync_log`

Per-run audit log for connector sync operations.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `BIGSERIAL` | Primary key |
| `connector_id` | `UUID` | FK → `connectors.id` (CASCADE DELETE) |
| `started_at` | `TIMESTAMPTZ` | Run start time |
| `finished_at` | `TIMESTAMPTZ` | Run end time (NULL if in progress) |
| `files_added` | `INT` | Documents ingested in this run |
| `files_updated` | `INT` | Documents re-ingested in this run |
| `files_deleted` | `INT` | Documents removed in this run |
| `error` | `TEXT` | Error message if the run failed |

### `reranker_versions`

Version history for fine-tuned cross-encoder reranker models.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `trained_at` | `TIMESTAMPTZ` | Training completion timestamp |
| `base_model` | `TEXT` | Base model used (e.g. `cross-encoder/ms-marco-MiniLM-L-6-v2`) |
| `ndcg_before` | `FLOAT` | NDCG score before fine-tuning |
| `ndcg_after` | `FLOAT` | NDCG score after fine-tuning |
| `pair_count` | `INT` | Number of training pairs used |
| `model_path` | `TEXT` | Filesystem path to the saved model |
| `active` | `BOOLEAN` | `true` = currently loaded by the reranker |

Only one row may have `active = true` at a time. `promote_model` / `rollback_model` toggle this flag.

### `oauth_tokens`

Unused since the cloud connectors were removed; nothing reads or writes it. It held encrypted
OAuth tokens, and rows from before the removal may still be there.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `user_id` | `UUID` | FK → `users.id` (CASCADE DELETE) |
| `provider` | `TEXT` | Provider name, e.g. `"microsoft"` |
| `access_token` | `TEXT` | Fernet-encrypted access token |
| `refresh_token` | `TEXT` | Fernet-encrypted refresh token (nullable) |
| `expires_at` | `TIMESTAMPTZ` | Access token expiry time |
| `scopes` | `TEXT[]` | Granted OAuth scopes |
| `created_at` | `TIMESTAMPTZ` | First token storage timestamp |
| `updated_at` | `TIMESTAMPTZ` | Last refresh timestamp |

`UNIQUE(user_id, provider)` — one token set per user per provider. Tokens are encrypted at rest using Fernet with `ENCRYPTION_KEY`.

---

### `annotations`

Free-text notes a user attaches to a retrieved chunk. A CDI: soft-deleted, never removed.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `chunk_id` | `INTEGER` | FK -> `document_chunks.id` (CASCADE on delete) |
| `conversation_id` | `UUID` | FK -> `conversations.id` (SET NULL on delete) |
| `user_id` | `UUID` | FK -> `users.id` (SET NULL on delete) - the author |
| `text` | `TEXT` | The annotation body. `NOT NULL` |
| `created_at` | `TIMESTAMPTZ` | Defaults to `NOW()` |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker (migration `0010`, CW-2e) |
| `deleted_by` | `UUID` | FK -> `users.id` - who retired it (migration `0010`) |

### `workspace_api_keys`

Scoped, revocable credentials for programmatic access to exactly one workspace. See
[WORKSPACE_API_KEYS.md](WORKSPACE_API_KEYS.md).

| Column | Type | Notes |
|--------|------|-------|
| `id` | `UUID` | Primary key |
| `workspace_id` | `UUID` | FK -> `workspaces.id` (CASCADE). The scope, and it cannot be overridden |
| `name` | `TEXT` | Human label shown in the Users screen. `NOT NULL` |
| `key_prefix` | `TEXT` | First characters of the key, indexed for lookup. `NOT NULL` |
| `key_hash` | `TEXT` | sha256 of the full key - the key itself is never stored. `NOT NULL` |
| `role` | `TEXT` | `viewer` / `editor` / `owner`; defaults to `viewer`. Never reaches global admin |
| `created_at` | `TIMESTAMPTZ` | Defaults to `NOW()` |
| `created_by` | `UUID` | FK -> `users.id` |
| `last_used_at` | `TIMESTAMPTZ` | Updated on successful resolution |
| `deleted_at` | `TIMESTAMPTZ` | Soft-delete marker |
| `revoked_at` | `TIMESTAMPTZ` | Set on revoke; the index below excludes revoked keys |
| `revoked_by` | `UUID` | FK -> `users.id` |

`idx_workspace_api_keys_prefix` is **partial** - `ON (key_prefix) WHERE revoked_at IS NULL`
- so a revoked key leaves the lookup path entirely rather than being filtered after it.

### `revoked_tokens`

The JWT deny-list (SEC-2). A token whose `jti` appears here is refused. The check is
**fail-closed**: if the lookup errors, the token is treated as revoked.

| Column | Type | Notes |
|--------|------|-------|
| `jti` | `UUID` | Primary key - the token's unique id |
| `expires_at` | `TIMESTAMPTZ` | When the row may be pruned; the token is dead regardless. `NOT NULL` |

Not a CDI: nothing references a `jti`, and a revocation that outlives its token is
harmless. This is the one table where deletion is correct, and it is deletion of expired
rows, not of live state.

## Indexes

| Index | Table | Columns | Type | Purpose |
|-------|-------|---------|------|---------|
| `document_chunks_embedding_hnsw_idx` | `document_chunks` | `embedding vector_cosine_ops` | HNSW | Approximate nearest-neighbour search |
| `document_chunks_document_id_idx` | `document_chunks` | `document_id` | B-tree | Chunk lookup by document |
| `document_chunks_chunk_index_idx` | `document_chunks` | `(document_id, chunk_index)` | B-tree | Ordered chunk retrieval |
| `document_chunks_tsv_gin_idx` | `document_chunks` | `chunk_tsv` | GIN | Independent lexical retrieval arm (full-text search) |
| `documents_filename_workspace_uidx` | `documents` | `(filename, COALESCE(workspace_id, sentinel))` | Unique, partial (`WHERE deleted_at IS NULL AND contributed_at IS NULL`) | One live document per filename per workspace |
| `documents_contribution_filename_uidx` | `documents` | `(filename, source_project_id)` | Unique, partial (live contributions only) | One live contribution per filename per source project (GKB-2) |
| `conversation_messages_conv_id_idx` | `conversation_messages` | `(conversation_id, created_at)` | B-tree | Ordered message history |
| `memories_embedding_hnsw_idx` | `memories` | `embedding vector_cosine_ops` | HNSW | Memory similarity retrieval |
| `entity_relations_source_idx` | `entity_relations` | `source_id` | B-tree | Outgoing relation lookup |
| `entity_relations_doc_idx` | `entity_relations` | `doc_id` | B-tree | Relations by document |
| `documents_workspace_idx` | `documents` | `workspace_id` | B-tree | Documents by workspace |
| `conversations_workspace_idx` | `conversations` | `workspace_id` | B-tree | Conversations by workspace |
| `connectors_workspace_idx` | `connectors` | `workspace_id` | B-tree | Connectors by workspace |
| `users_username_idx` | `users` | `username` | B-tree | Username lookup at login |
| `idx_workspace_members_user` | `workspace_members` | `user_id` | B-tree | Workspaces per user |
| `answer_feedback_created_idx` | `answer_feedback` | `created_at` | B-tree | Feedback time-range queries |
| `answer_feedback_message_idx` | `answer_feedback` | `message_id` | B-tree | Feedback by message |
| `idx_<table>_deleted_at` | `documents`, `conversations`, `memories`, `users`, `workspaces`, `connectors`, `annotations` | `deleted_at` | B-tree, partial (`WHERE deleted_at IS NULL`) | The live-rows filter every CDI read carries (Clark-Wilson) |
| `idx_documents_source_id` | `documents` | `source_id` | B-tree | Documents by connector |
| `idx_annotations_chunk` | `annotations` | `chunk_id` | B-tree | Annotations on a chunk |
| `idx_workspace_api_keys_prefix` | `workspace_api_keys` | `key_prefix` | B-tree, partial (`WHERE revoked_at IS NULL`) | Key lookup on every API-key request |
| `users_username_key`, `users_email_key` | `users` | `username`; `email` | Unique | One account per name and per address |
| `entities_name_type_key` | `entities` | `(name, type)` | Unique | One entity per name and type |
| `oauth_tokens_user_id_provider_key` | `oauth_tokens` | `(user_id, provider)` | Unique | One token per user per provider |

### HNSW parameters

```sql
CREATE INDEX ... USING hnsw (embedding vector_cosine_ops)
WITH (m = 16, ef_construction = 64);
```

- **`m = 16`** — bi-directional links per node; higher → better recall, larger index.
- **`ef_construction = 64`** — build-time candidate list; higher → slower build, better recall.
- **`ef_search = 100`** — set once per pooled connection (`SET hnsw.ef_search = 100`), and read
  back with a warning if it did not stick (a transaction-pooling proxy drops it). A
  workspace-scoped transaction (`get_connection(scope=<workspace>)`) overrides it with
  `SET LOCAL hnsw.ef_search = 400` and `hnsw.iterative_scan = strict_order`: under row-level
  security the index's global candidates are filtered *after* the scan, and without the
  iterative scan a scoped search returned as few as 0 of 40 requested rows (ADR-5).
- **Distance:** cosine similarity (`vector_cosine_ops`).

---

## Cascade Behaviour

| Delete | Effect |
|--------|--------|
| `documents` row | Cascades to `document_chunks` and `entity_relations` (via `doc_id`) |
| `document_chunks` row | Cascades to `chunk_stats`, `annotations` and `entity_relations` (via `chunk_id`) |
| `entities` row | Cascades to `entity_relations` |
| `conversations` row | Cascades to `conversation_messages`; sets `memories.source_conv`, `answer_feedback.conversation_id` and `annotations.conversation_id` to NULL |
| `conversation_messages` row | Sets `answer_feedback.message_id` to NULL |
| `workspaces` row | Cascades to `workspace_members`, `workspace_api_keys` and `connectors` (and from there `connector_sync_log`); sets `documents.workspace_id`, `documents.source_project_id`, `conversations.workspace_id`, `memories.workspace_id` and `answer_feedback.workspace_id` to NULL |
| `users` row | Cascades to `workspace_members` and `oauth_tokens`; sets `annotations.user_id` to NULL. **Refused** (`NO ACTION`) while any audit column names the user: `deleted_by` on seven tables, `created_by` on `connectors` and `workspace_api_keys`, `revoked_by`, and `documents.contributed_by` / `archived_by` |
| `connectors` row | Cascades to `connector_sync_log` |

These describe the database's `ON DELETE` actions, which only a **purge** exercises. The
normal "delete" on every CDI is a soft delete (`deleted_at`), which cascades nothing — see
the Clark-Wilson section of `CLAUDE.md`.

---

## Row-level security

Migrations `0017`/`0018` (P2-1b, ADR-5) enable row-level security on the ten tables that hold
or inherit a workspace: `documents`, `conversations`, `memories`, `answer_feedback`,
`connectors`, `workspace_api_keys`, `workspace_members` directly on `workspace_id`, and
`document_chunks`, `conversation_messages`, `annotations` through their parent row. Each has
the policy `localchat_workspace_isolation`, comparing the workspace to the transaction-local
`app.workspace_id`. `documents` and `document_chunks` also carry `localchat_global_read`
(migration `0019`, GKB-1), a `FOR SELECT` policy that lets a scoped transaction read live
contributions in the global tier and write none of them. All ten also carry
`localchat_all_workspaces` (migration `0022`, QP-5): it admits a transaction that set
`app.all_workspaces = on`, which `get_connection(scope=ALL_WORKSPACES)` does, for any role but
`localchat_scoped`. That makes twenty-two policies on ten tables. (Migration `0021`'s
`localchat_app_transition`, which let the application read every row on an unscoped path,
was dropped by `0023` once every path named a scope.)

`FORCE ROW LEVEL SECURITY` is on (migration `0023`), so the policies bind every role but a
superuser, the tables' owner included: a transaction that names neither a workspace nor the
flag sees no rows. `get_connection(scope=<workspace>)` switches the transaction into
`localchat_scoped` with `SET LOCAL ROLE` and sets `app.workspace_id`; `ALL_WORKSPACES` stays on
the connection's own identity and sets `app.all_workspaces`. The role and its grants are
re-created at every boot (`_apply_scoped_role()`), because `pg_dump` never carries a role.

---

## Notes

- The `embedding` column uses the `pgvector` custom type (`vector(768)`). The extension must be installed: `CREATE EXTENSION IF NOT EXISTS vector;`.
- Embedding dimension is fixed at **768**. A change of embedding model needs no migration: `embedding_model` (migration `0025`) records which model made each vector, and the application embeds the others again in the background.
- Timestamps without timezone (`TIMESTAMP`) are written as UTC by the application. Newer tables use `TIMESTAMPTZ`.
- Message content and long-term memories are encrypted at rest with `cryptography.fernet`. The `ENCRYPTION_KEY` env var (legacy alias: `TOKEN_ENCRYPTION_KEY`) must be a valid Fernet key (base64url-encoded 32-byte key); production refuses to start otherwise.
- `documents.content` and `document_chunks.chunk_text` are **not** encrypted. `chunk_tsv` is generated from `chunk_text`, so encrypting it would remove hybrid search's lexical arm — see SECURITY.md.
