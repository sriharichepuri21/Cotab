"""turn on pg_trgm for searches that forgive typos

Revision ID: 7d3e9a1c5b20
Revises: 2ce42ea98be9

Searches fall back to pg_trgm's strict_word_similarity when the exact search
finds nothing ("starbuks" -> Starbucks). Supabase ships the extension; this
only switches it on. SQLite gets a Python copy at connect (app.db.session).
Not dropped on downgrade: other things may use it.
"""

from alembic import op

revision = "7d3e9a1c5b20"
down_revision = "2ce42ea98be9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")


def downgrade() -> None:
    pass
