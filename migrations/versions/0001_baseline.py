"""Base schema: the tables as they stood when Alembic was adopted (2026-05-30).

Every later column, index, table and policy is its own migration, so this file does not
change. ``IF NOT EXISTS`` throughout: a database from before Alembic already has these tables
and only needs the revision recorded.

Revision ID: 0001
Revises:
Create Date: 2026-01-01
"""
from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = (
    "CREATE EXTENSION IF NOT EXISTS vector",
    """
    CREATE TABLE IF NOT EXISTS documents (
        id SERIAL PRIMARY KEY,
        filename VARCHAR(255) NOT NULL,
        content TEXT,
        metadata JSONB,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS document_chunks (
        id SERIAL PRIMARY KEY,
        document_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
        chunk_text TEXT NOT NULL,
        chunk_index INTEGER NOT NULL,
        embedding vector(768),
        metadata JSONB,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS document_chunks_embedding_hnsw_idx
    ON document_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64)
    """,
    """
    CREATE INDEX IF NOT EXISTS document_chunks_document_id_idx
    ON document_chunks (document_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS document_chunks_chunk_index_idx
    ON document_chunks (document_id, chunk_index)
    """,
    """
    CREATE TABLE IF NOT EXISTS conversations (
        id UUID PRIMARY KEY,
        title VARCHAR(255) NOT NULL DEFAULT 'New Conversation',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS entities (
        id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name      TEXT NOT NULL,
        type      VARCHAR(50) NOT NULL,
        doc_count INTEGER DEFAULT 1,
        UNIQUE(name, type)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS entity_relations (
        source_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
        target_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
        doc_id    INTEGER REFERENCES documents(id) ON DELETE CASCADE,
        chunk_id  INTEGER REFERENCES document_chunks(id) ON DELETE CASCADE,
        relation  VARCHAR(50) DEFAULT 'mentioned_with',
        weight    FLOAT DEFAULT 1.0,
        PRIMARY KEY (source_id, target_id, chunk_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS entity_relations_source_idx
    ON entity_relations (source_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS entity_relations_doc_idx
    ON entity_relations (doc_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS memories (
        id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        content     TEXT NOT NULL,
        embedding   vector(768),
        source_conv UUID REFERENCES conversations(id) ON DELETE SET NULL,
        memory_type VARCHAR(20) DEFAULT 'fact',
        confidence  FLOAT DEFAULT 1.0,
        created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_used   TIMESTAMP,
        use_count   INTEGER DEFAULT 0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS memories_embedding_hnsw_idx
    ON memories USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64)
    """,
    """
    CREATE TABLE IF NOT EXISTS conversation_messages (
        id SERIAL PRIMARY KEY,
        conversation_id UUID NOT NULL
            REFERENCES conversations(id) ON DELETE CASCADE,
        role VARCHAR(20) NOT NULL,
        content TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS conversation_messages_conv_id_idx
    ON conversation_messages (conversation_id, created_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS workspaces (
        id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name          TEXT NOT NULL,
        description   TEXT DEFAULT '',
        system_prompt TEXT DEFAULT '',
        model_class   TEXT,
        created_at    TIMESTAMPTZ DEFAULT NOW()
    )
    """,
    """
    INSERT INTO workspaces (name, description)
    SELECT 'Default', 'Default workspace'
    WHERE NOT EXISTS (SELECT 1 FROM workspaces)
    """,
    """
    CREATE TABLE IF NOT EXISTS answer_feedback (
        id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        message_id       INTEGER REFERENCES conversation_messages(id)
                             ON DELETE SET NULL,
        conversation_id  UUID REFERENCES conversations(id)
                             ON DELETE SET NULL,
        rating           SMALLINT NOT NULL,
        feedback_type    TEXT DEFAULT 'answer_quality',
        correct_doc_ids  TEXT[] DEFAULT '{}',
        workspace_id     UUID REFERENCES workspaces(id) ON DELETE SET NULL,
        created_at       TIMESTAMPTZ DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS answer_feedback_created_idx
    ON answer_feedback (created_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS answer_feedback_message_idx
    ON answer_feedback (message_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS chunk_stats (
        chunk_id                 INTEGER PRIMARY KEY
                                     REFERENCES document_chunks(id)
                                     ON DELETE CASCADE,
        retrieved_count          INTEGER DEFAULT 0,
        positive_feedback_count  INTEGER DEFAULT 0,
        negative_feedback_count  INTEGER DEFAULT 0,
        last_retrieved_at        TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS connectors (
        id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id   UUID REFERENCES workspaces(id) ON DELETE CASCADE,
        connector_type TEXT NOT NULL,
        display_name   TEXT NOT NULL,
        config         JSONB NOT NULL DEFAULT '{}',
        enabled        BOOLEAN NOT NULL DEFAULT true,
        sync_interval  INT NOT NULL DEFAULT 900,
        last_sync_at   TIMESTAMPTZ,
        last_error     TEXT,
        created_at     TIMESTAMPTZ DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS connectors_workspace_idx
    ON connectors (workspace_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS connector_sync_log (
        id             BIGSERIAL PRIMARY KEY,
        connector_id   UUID REFERENCES connectors(id) ON DELETE CASCADE,
        started_at     TIMESTAMPTZ DEFAULT NOW(),
        finished_at    TIMESTAMPTZ,
        files_added    INT DEFAULT 0,
        files_updated  INT DEFAULT 0,
        files_deleted  INT DEFAULT 0,
        error          TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        username        TEXT UNIQUE NOT NULL,
        email           TEXT UNIQUE,
        hashed_password TEXT NOT NULL,
        is_active       BOOLEAN NOT NULL DEFAULT TRUE,
        role            TEXT NOT NULL DEFAULT 'user',
        created_at      TIMESTAMPTZ DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS users_username_idx ON users (username)
    """,
    """
    CREATE TABLE IF NOT EXISTS workspace_members (
        workspace_id  UUID REFERENCES workspaces(id) ON DELETE CASCADE,
        user_id       UUID REFERENCES users(id) ON DELETE CASCADE,
        role          TEXT NOT NULL DEFAULT 'viewer',
        created_at    TIMESTAMPTZ DEFAULT NOW(),
        PRIMARY KEY (workspace_id, user_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_workspace_members_user
    ON workspace_members (user_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS reranker_versions (
        id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        trained_at  TIMESTAMPTZ DEFAULT NOW(),
        base_model  TEXT,
        ndcg_before FLOAT,
        ndcg_after  FLOAT,
        pair_count  INT,
        model_path  TEXT,
        active      BOOLEAN NOT NULL DEFAULT FALSE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_tokens (
        id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id       UUID REFERENCES users(id) ON DELETE CASCADE,
        provider      TEXT NOT NULL,
        access_token  TEXT NOT NULL,
        refresh_token TEXT,
        expires_at    TIMESTAMPTZ,
        scopes        TEXT[],
        created_at    TIMESTAMPTZ DEFAULT NOW(),
        updated_at    TIMESTAMPTZ DEFAULT NOW(),
        UNIQUE (user_id, provider)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS annotations (
        id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        chunk_id        INTEGER REFERENCES document_chunks(id) ON DELETE CASCADE,
        conversation_id UUID REFERENCES conversations(id) ON DELETE SET NULL,
        user_id         UUID REFERENCES users(id) ON DELETE SET NULL,
        text            TEXT NOT NULL,
        created_at      TIMESTAMPTZ DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_annotations_chunk
    ON annotations (chunk_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS revoked_tokens (
        jti        UUID PRIMARY KEY,
        expires_at TIMESTAMPTZ NOT NULL
    )
    """,
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    """No-op: dropping the base tables would destroy every document and conversation."""
