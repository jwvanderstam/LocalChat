"""Records which embedding model made each stored vector.

Two models' vectors cannot be compared, and two of the same width compare without an error,
so nothing but this name tells them apart. ``NULL`` is a vector from before the column: its
model is unknown, so search leaves it out and the application makes it again.
"""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

TABLES = ("document_chunks", "memories")


def upgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS embedding_model TEXT")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS embedding_model")
