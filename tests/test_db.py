import sqlite3

import pytest

from app import db
from tests.conftest import apply_schema


def test_schema_files_end_at_code_version(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_connect_refuses_missing_database_and_does_not_create_it(tmp_path):
    path = tmp_path / "news.db"
    with pytest.raises(db.SchemaError, match="not found"):
        db.connect(path)
    assert not path.exists()


def test_connect_refuses_outdated_schema(tmp_path):
    path = tmp_path / "news.db"
    old = sqlite3.connect(path)
    old.execute("PRAGMA user_version = 1")
    old.close()
    with pytest.raises(db.SchemaError, match="version 1"):
        db.connect(path)


def test_connect_accepts_current_schema_with_foreign_keys_on(tmp_path):
    path = tmp_path / "news.db"
    new = sqlite3.connect(path)
    apply_schema(new)
    new.close()
    conn = db.connect(path)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
