"""Restrict app tables to server-side access.

Revision ID: b412e05ca913
Revises: c7b1e8a9d0f2
"""

from alembic import op

revision = "b412e05ca913"
down_revision = "c7b1e8a9d0f2"
branch_labels = None
depends_on = None

_TABLES = (
    "alembic_version",
    "profiles",
    "chat_threads",
    "chat_messages",
    "message_citations",
    "shared_snapshots",
    "source_documents",
    "document_chunks",
)
_TARGETS = ", ".join(f"public.{table}" for table in _TABLES)
_PRIVILEGES = "SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER"


def upgrade() -> None:
    """Keep Supabase Auth separate from the FastAPI service's table access."""
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"REVOKE ALL ON TABLE {_TARGETS} FROM anon, authenticated")
    # Abort the migration if inherited grants still allow access or the backend
    # cannot use the tables. PostgreSQL rolls back the ACLs and version together.
    for table in _TABLES:
        op.execute(
            f"""
            DO $check$
            BEGIN
                IF has_table_privilege('anon', 'public.{table}', '{_PRIVILEGES}')
                    OR has_table_privilege('authenticated', 'public.{table}', '{_PRIVILEGES}')
                    OR NOT has_table_privilege('service_role', 'public.{table}', 'SELECT')
                THEN
                    RAISE EXCEPTION 'Unexpected access for public.{table}';
                END IF;
            END;
            $check$;
            """
        )


def downgrade() -> None:
    """Restore the seven explicit privileges observed before this change."""
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"GRANT {_PRIVILEGES} ON TABLE {_TARGETS} TO anon, authenticated")
