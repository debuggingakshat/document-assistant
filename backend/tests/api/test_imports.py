"""Check the history reader in a fresh interpreter before API initialization."""

import subprocess
import sys
from pathlib import Path


def test_standalone_history_reader():
    subprocess.run(
        [sys.executable, "-c", "from app.database.chats import list_messages"],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        timeout=30,
    )
