import json
import sqlite3

import pytest

from app.db import ROOT


def apply_schema(conn: sqlite3.Connection, up_to: int | None = None) -> None:
    """Apply db/*.sql in order, like db/migrate.sh does with the sqlite3 tool."""
    for path in sorted((ROOT / "db").glob("[0-9][0-9][0-9]_*.sql")):
        if up_to is None or int(path.name[:3]) <= up_to:
            conn.executescript(path.read_text(encoding="utf-8"))


def apply_telemetry_schema(conn: sqlite3.Connection) -> None:
    """Apply db/telemetry/*.sql, the schema of telemetry.db."""
    for path in sorted((ROOT / "db" / "telemetry").glob("[0-9][0-9][0-9]_*.sql")):
        conn.executescript(path.read_text(encoding="utf-8"))


@pytest.fixture
def conn():
    """In-memory database with the full schema, one source and two topics.

    Topic 1 (autonomous-systems) and topic 2 (space), see two_test_topics.
    """
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    apply_schema(connection)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("INSERT INTO sources (id, name, url) VALUES (1, 'Test feed', 'https://example.com/feed')")
    two_test_topics(connection)
    yield connection
    connection.close()


def two_test_topics(conn) -> None:
    """Replace the topics the migrations created with two active test topics:
    1 = autonomous-systems, 2 = space. Tests don't depend on the real feed list."""
    conn.execute("DELETE FROM subscriptions")
    conn.execute("DELETE FROM topics WHERE id > 2")
    conn.execute("UPDATE topics SET active = 1 WHERE id = 1")
    conn.execute("UPDATE topics SET slug = 'space', name = 'Space', subject = 'Space Digest' WHERE id = 2")
    conn.commit()


def add_article(conn, article_id, *, status="new", title=None, url=None, final_url=None, full_text=None):
    conn.execute(
        "INSERT INTO articles (id, source_id, url, url_hash, title, status, final_url, full_text) "
        "VALUES (?, 1, ?, ?, ?, ?, ?, ?)",
        (article_id, url or f"https://example.com/{article_id}", f"hash{article_id}",
         title or f"Article {article_id}", status, final_url, full_text),
    )
    conn.commit()


def add_score(conn, article_id, topic_id=1, *, score=7, status="selected", tags=("aerial",), override=None):
    conn.execute(
        "INSERT INTO article_topics (article_id, topic_id, score, reason, tags, status, override) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (article_id, topic_id, score, f"reason {article_id}", json.dumps(list(tags)), status, override),
    )
    conn.commit()


def add_recipient(conn, recipient_id, *topic_ids, active=True):
    conn.execute("INSERT INTO recipients (id, email, active) VALUES (?, ?, ?)",
                 (recipient_id, f"r{recipient_id}@example.com", int(active)))
    conn.executemany("INSERT INTO subscriptions (recipient_id, topic_id) VALUES (?, ?)",
                     [(recipient_id, t) for t in topic_ids])
    conn.commit()


def add_digest(conn, topic_id=1, status="draft"):
    """A digest; status "sent" also sets sent_at, as sending it to everyone would."""
    digest_id = conn.execute(
        "INSERT INTO digests (topic_id, period_start, period_end, subject, body_md, body_html, status, sent_at) "
        "VALUES (?, '2026-10-26T00:00:00Z', '2026-11-01T00:00:00Z', 's', '# Kop\n\nTekst', '<p>h</p>', ?, "
        "CASE WHEN ? = 'sent' THEN strftime('%Y-%m-%dT%H:%M:%SZ', 'now') END)",
        (topic_id, status, status),
    ).lastrowid
    conn.commit()
    return digest_id
