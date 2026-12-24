"""Drops three tables nothing reads or writes: two of GraphRAG's and `oauth_tokens`.

The one exception to the rule that a migration never destroys (docs/MIGRATIONS.md).
`oauth_tokens` may still hold Google and Microsoft sign-in tokens, which no feature can use
and no screen can remove. The rows are gone for good; `downgrade()` brings back empty tables.
"""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No CASCADE: something unexpected that depends on one of these must stop the migration.
    op.execute("DROP TABLE IF EXISTS entity_relations, entities, oauth_tokens")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS entities (
            id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name      TEXT NOT NULL,
            type      VARCHAR(50) NOT NULL,
            doc_count INTEGER DEFAULT 1,
            UNIQUE(name, type)
        )
        """
    )
    op.execute(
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
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS entity_relations_source_idx ON entity_relations (source_id)")
    op.execute("CREATE INDEX IF NOT EXISTS entity_relations_doc_idx ON entity_relations (doc_id)")
    op.execute(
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
        """
    )
