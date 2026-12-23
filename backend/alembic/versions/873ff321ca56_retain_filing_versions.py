"""Allow archived filing versions and protect cited chunks from deletion."""

from alembic import op

revision = "873ff321ca56"
down_revision = "71b8e504c327"
branch_labels = None
depends_on = None


def _citation_fk(action: str) -> None:
    name = "message_citations_chunk_id_fkey"
    op.drop_constraint(name, "message_citations", type_="foreignkey")
    op.create_foreign_key(
        name,
        "message_citations",
        "document_chunks",
        ["chunk_id"],
        ["id"],
        ondelete=action,
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "CREATE UNIQUE INDEX uq_active_accession ON source_documents (accession_number) "
        "WHERE metadata ->> 'retired_index' IS NULL"
    )
    op.drop_constraint(
        "source_documents_accession_number_key", "source_documents", type_="unique"
    )
    _citation_fk("RESTRICT")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    # Refuse to expose archived rows to readers that predate versioning.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM source_documents WHERE metadata ->> 'retired_index' IS NOT NULL) THEN
                RAISE EXCEPTION 'Retained filings prevent downgrade';
            END IF;
        END $$;
    """)
    op.create_unique_constraint(
        "source_documents_accession_number_key",
        "source_documents",
        ["accession_number"],
    )
    op.drop_index("uq_active_accession", table_name="source_documents")
    _citation_fk("CASCADE")
