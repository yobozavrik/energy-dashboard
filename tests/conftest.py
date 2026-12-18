import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    """Point the app at an empty temporary SQLite database."""
    from energy_dashboard.core import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    return db


@pytest.fixture()
def bot_token():
    return "123456:TEST_ONLY_FAKE_TOKEN_abcdefghijklmnopqrstuv"
