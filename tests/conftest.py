import sqlite3

import pytest

from app.db import ROOT


def apply_schema(conn: sqlite3.Connection) -> None:
    """Apply db/*.sql in order, like db/migrate.sh does with the sqlite3 tool."""
    for path in sorted((ROOT / "db").glob("[0-9][0-9][0-9]_*.sql")):
        conn.executescript(path.read_text(encoding="utf-8"))


@pytest.fixture
def conn():
    """In-memory database with the full schema and one source."""
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    apply_schema(connection)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("INSERT INTO sources (id, name, url) VALUES (1, 'Test feed', 'https://example.com/feed')")
    connection.commit()
    yield connection
    connection.close()


def add_article(conn, article_id, *, status="new", title=None, url=None, final_url=None):
    conn.execute(
        "INSERT INTO articles (id, source_id, url, url_hash, title, status, final_url) VALUES (?, 1, ?, ?, ?, ?, ?)",
        (article_id, url or f"https://example.com/{article_id}", f"hash{article_id}",
         title or f"Article {article_id}", status, final_url),
    )
    conn.commit()
