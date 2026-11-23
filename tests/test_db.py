import sqlite3

import pytest

from app import db
from tests.conftest import ROOT, add_digest, add_recipient, apply_schema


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


def test_first_successful_send_sets_digest_sent_at(conn):
    add_recipient(conn, 1, 1)
    add_recipient(conn, 2, 1)
    digest_id = add_digest(conn, topic_id=1)

    def sent_at():
        return conn.execute("SELECT sent_at FROM digests WHERE id = ?", (digest_id,)).fetchone()[0]

    conn.execute("INSERT INTO sends (digest_id, recipient_id, sent_at, status) "
                 "VALUES (?, 1, '2026-11-02T06:00:00Z', 'failed')", (digest_id,))
    assert sent_at() is None  # a failed send reaches nobody
    conn.execute("""INSERT INTO sends (digest_id, recipient_id, sent_at, status) VALUES (?, 1, '2026-11-02T07:00:00Z', 'sent')
                    ON CONFLICT (digest_id, recipient_id) DO UPDATE SET sent_at = excluded.sent_at, status = excluded.status""",
                 (digest_id,))  # the mailer's retry
    assert sent_at() == "2026-11-02T07:00:00Z"
    conn.execute("INSERT INTO sends (digest_id, recipient_id, sent_at, status) "
                 "VALUES (?, 2, '2026-11-02T08:00:00Z', 'sent')", (digest_id,))
    assert sent_at() == "2026-11-02T07:00:00Z"  # stays the first


def test_migration_10_fills_in_sent_at_of_earlier_editions():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    apply_schema(conn, up_to=9)
    conn.execute("INSERT INTO recipients (id, email) VALUES (1, 'r1@example.com')")
    digests = {}
    for name, status in (("sent", "sent"), ("partly", "draft"), ("draft", "draft"), ("no_sends", "sent")):
        digests[name] = conn.execute(
            "INSERT INTO digests (topic_id, created_at, period_start, period_end, subject, body_md, body_html, status) "
            "VALUES (1, '2026-11-02T06:00:00Z', 'a', 'b', 's', 'm', 'h', ?)", (status,)).lastrowid
    conn.executemany("INSERT INTO sends (digest_id, recipient_id, sent_at, status) VALUES (?, 1, ?, 'sent')",
                     [(digests["sent"], "2026-11-02T07:00:00Z"), (digests["partly"], "2026-11-02T07:30:00Z")])
    conn.commit()

    conn.executescript((db.ROOT / "db" / "010_digests_sent_at.sql").read_text(encoding="utf-8"))

    sent_at = {name: conn.execute("SELECT sent_at FROM digests WHERE id = ?", (i,)).fetchone()[0]
               for name, i in digests.items()}
    assert sent_at == {"sent": "2026-11-02T07:00:00Z", "partly": "2026-11-02T07:30:00Z", "draft": None,
                       "no_sends": "2026-11-02T06:00:00Z"}


def test_telemetry_migration_5_splits_events_into_views_and_clicks():
    telemetry = sqlite3.connect(":memory:")
    files = sorted((ROOT / "db" / "telemetry").glob("[0-9][0-9][0-9]_*.sql"))
    for path in files[:4]:
        telemetry.executescript(path.read_text(encoding="utf-8"))
    telemetry.executemany(
        "INSERT INTO events (id, at, kind, visitor, new_visitor, topic_id, digest_id, article_id, position, via) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(1, "2026-11-16T08:00:00Z", "view", "a", 1, 2, 5, None, None, "email"),
         (2, "2026-11-16T08:01:00Z", "click", "a", 0, 2, 5, 40, 3, "email"),
         (3, "2026-11-17T09:00:00Z", "view", "b", 1, 3, 6, None, None, "site")])
    telemetry.executescript(files[4].read_text(encoding="utf-8"))

    assert telemetry.execute("PRAGMA user_version").fetchone()[0] == 5
    assert telemetry.execute("SELECT * FROM digest_views ORDER BY id").fetchall() == [
        (1, "2026-11-16T08:00:00Z", "a", 1, 2, 5, "email"), (3, "2026-11-17T09:00:00Z", "b", 1, 3, 6, "site")]
    assert telemetry.execute("SELECT * FROM article_clicks").fetchall() == [
        (2, "2026-11-16T08:01:00Z", "a", 0, 2, 5, 40, 3, "email")]
    assert telemetry.execute("SELECT count(*) FROM sqlite_master WHERE name = 'events'").fetchone()[0] == 0
