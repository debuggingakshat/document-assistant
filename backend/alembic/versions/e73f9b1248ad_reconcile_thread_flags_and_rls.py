"""Reconcile existing Supabase thread preferences and row security on fresh installs."""

from alembic import op

revision = "e73f9b1248ad"
down_revision = "b412e05ca913"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    # Some installations already have both flags and user preferences.
    op.execute(
        """
        ALTER TABLE public.chat_threads
            ADD COLUMN IF NOT EXISTS is_pinned BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS is_archived BOOLEAN NOT NULL DEFAULT false
        """
    )
    # IF NOT EXISTS alone silently accepts incompatible pre-existing columns.
    op.execute(
        """
        DO $check$
        BEGIN
            IF (SELECT count(*) FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'chat_threads'
                  AND column_name IN ('is_pinned', 'is_archived')
                  AND data_type = 'boolean' AND is_nullable = 'NO'
                  AND column_default = 'false') <> 2 THEN
                RAISE EXCEPTION 'Unexpected chat thread flag definition';
            END IF;
        END;
        $check$
        """
    )
    # Supabase already enables RLS on these tables in the hosted database.
    for table in (
        "alembic_version",
        "profiles",
        "shared_snapshots",
        "source_documents",
        "document_chunks",
    ):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Keep existing preferences and protections when rolling application code back."""
    # Their provenance cannot be determined after upgrade.
