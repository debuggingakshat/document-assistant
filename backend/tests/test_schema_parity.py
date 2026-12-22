"""Check the SQL for reconciling fresh and existing Supabase installations."""

from io import StringIO
from pathlib import Path

from alembic.config import Config

from alembic import command
from app.database.models.chat_threads import ChatThread


def test_schema_parity_upgrade() -> None:
    output = StringIO()
    config = Config(
        str(Path(__file__).resolve().parents[1] / "alembic.ini"), output_buffer=output
    )
    command.upgrade(config, "b412e05ca913:e73f9b1248ad", sql=True)
    sql = output.getvalue()
    for name in ("is_pinned", "is_archived"):
        column = ChatThread.__table__.c[name]
        assert not column.nullable
        assert str(column.server_default.arg) == "false"
        assert f"ADD COLUMN IF NOT EXISTS {name} BOOLEAN NOT NULL DEFAULT false" in sql
    for table in (
        "alembic_version",
        "profiles",
        "shared_snapshots",
        "source_documents",
        "document_chunks",
    ):
        assert f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY" in sql
    assert "SET LOCAL lock_timeout" in sql
    assert "DROP COLUMN" not in sql
    assert "GRANT " not in sql
    assert "UPDATE public.chat_threads" not in sql

    rollback = StringIO()
    config.output_buffer = rollback
    command.downgrade(config, "e73f9b1248ad:b412e05ca913", sql=True)
    assert "DROP COLUMN" not in rollback.getvalue()
    assert "DISABLE ROW LEVEL SECURITY" not in rollback.getvalue()
