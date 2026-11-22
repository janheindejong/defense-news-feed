"""Readers' likes (a thumbs up) on the articles in a sent edition.

Likes are in telemetry.db (schema in db/telemetry/), with the views and clicks
(app.events), so the reader site can write them while news.db stays read-only
for it. A like is anonymous: the visitor is the random id in the reader's
"lezer" cookie. One like per visitor per article per topic; liking again keeps
it, withdrawing deletes it.

People like an article with the thumbs up button on the reader's edition page
(POST /leuk), which also shows how many people liked it (counts).

The admin counts them per article, edition, topic and feed (app.reach).
"""

import sqlite3

from app import db

# The words in the reader's form (Dutch): "op" likes, "geen" withdraws the like.
VALUES = ("op", "geen")


def like(telemetry: sqlite3.Connection, *, visitor: str, article_id: int, topic_id: int, digest_id: int) -> None:
    """Store a visitor's like of an article in a topic (again: keep it, with the newest edition)."""
    now = db.utc_now()
    with telemetry:
        telemetry.execute(
            """
            INSERT INTO likes (visitor, article_id, topic_id, digest_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (visitor, article_id, topic_id) DO UPDATE SET
                digest_id = excluded.digest_id, updated_at = excluded.updated_at
            """,
            (visitor, article_id, topic_id, digest_id, now, now),
        )


def unlike(telemetry: sqlite3.Connection, *, visitor: str, article_id: int, topic_id: int) -> None:
    with telemetry:
        telemetry.execute("DELETE FROM likes WHERE visitor = ? AND article_id = ? AND topic_id = ?",
                          (visitor, article_id, topic_id))


def liked_by(telemetry: sqlite3.Connection, visitor: str, topic_id: int) -> set[int]:
    """The articles one visitor liked in one topic."""
    rows = telemetry.execute("SELECT article_id FROM likes WHERE visitor = ? AND topic_id = ?", (visitor, topic_id))
    return {r["article_id"] for r in rows}


def counts(telemetry: sqlite3.Connection, topic_id: int, article_id: int | None = None) -> dict[int, int]:
    """{article_id: number of likes} in one topic (all its editions), or for one article."""
    rows = telemetry.execute(
        "SELECT article_id, count(*) AS n FROM likes WHERE topic_id = ? AND (? IS NULL OR article_id = ?) "
        "GROUP BY article_id",
        (topic_id, article_id, article_id),
    )
    return {r["article_id"]: r["n"] for r in rows}


def edition_article(conn: sqlite3.Connection, digest_id: int, article_id: int) -> int | None:
    """The topic id if the article is in that sent edition (so it can be liked), else None."""
    row = conn.execute(
        """
        SELECT d.topic_id FROM digests d JOIN digest_articles da ON da.digest_id = d.id
        WHERE d.id = ? AND da.article_id = ? AND d.sent_at IS NOT NULL
        """,
        (digest_id, article_id),
    ).fetchone()
    return row["topic_id"] if row else None
