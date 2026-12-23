"""Require one chunk per position in a filing."""

from alembic import op

revision = "71b8e504c327"
down_revision = "e73f9b1248ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Let PostgreSQL reject duplicates. Deleting either row could cascade to citations.
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_unique_constraint(
        "uq_document_chunk_position", "document_chunks", ["document_id", "chunk_index"]
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_constraint("uq_document_chunk_position", "document_chunks", type_="unique")
