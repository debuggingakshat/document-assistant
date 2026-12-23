from unittest.mock import MagicMock

from app.retrieval.queries import search_keyword, search_semantic


def test_dense_sparse_and_fallback_exclude_retired_filings():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.fetchall.return_value = []
    search_semantic(conn, [0.25] * 768)
    search_keyword(conn, "Apple revenue growth")
    statements = [str(call.args[0]) for call in conn.execute.call_args_list]
    assert len(statements) == 3
    for sql in statements:
        assert "sd.metadata ->> 'retired_index' IS NULL" in sql


def test_filing_version_migration_preserves_citations():
    from io import StringIO
    from pathlib import Path

    from alembic.config import Config

    from alembic import command

    output = StringIO()
    config = Config(
        str(Path(__file__).resolve().parents[2] / "alembic.ini"), output_buffer=output
    )
    command.upgrade(config, "71b8e504c327:873ff321ca56", sql=True)
    sql = output.getvalue()
    assert "CREATE UNIQUE INDEX uq_active_accession" in sql
    assert "WHERE metadata ->> 'retired_index' IS NULL" in sql
    assert "REFERENCES document_chunks (id) ON DELETE RESTRICT" in sql
    assert "DELETE FROM" not in sql
    output = StringIO()
    config.output_buffer = output
    command.downgrade(config, "873ff321ca56:71b8e504c327", sql=True)
    assert "Retained filings prevent downgrade" in output.getvalue()
