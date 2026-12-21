from io import StringIO
from pathlib import Path

from alembic.config import Config

from alembic import command


def test_browser_access_migration_sql() -> None:
    output = StringIO()
    config = Config(
        str(Path(__file__).resolve().parents[1] / "alembic.ini"), output_buffer=output
    )
    command.upgrade(config, "c7b1e8a9d0f2:b412e05ca913", sql=True)
    sql = output.getvalue()
    tables = (
        "alembic_version",
        "profiles",
        "chat_threads",
        "chat_messages",
        "message_citations",
        "shared_snapshots",
        "source_documents",
        "document_chunks",
    )
    targets = ", ".join(f"public.{table}" for table in tables)
    assert f"REVOKE ALL ON TABLE {targets} FROM anon, authenticated;" in sql
    assert sql.count("REVOKE ") == 1
    assert "GRANT " not in sql
    assert "BEGIN;" in sql and "COMMIT;" in sql
    for table in tables:
        for role in ("anon", "authenticated", "service_role"):
            assert f"has_table_privilege('{role}', 'public.{table}'" in sql
    rollback = StringIO()
    config.output_buffer = rollback
    command.downgrade(config, "b412e05ca913:c7b1e8a9d0f2", sql=True)
    assert f"ON TABLE {targets} TO anon, authenticated;" in rollback.getvalue()
