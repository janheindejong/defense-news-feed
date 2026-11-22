"""Readers' likes (a thumbs up) on the articles in a sent edition.

Likes are in telemetry.db (schema in db/telemetry/), with the views and clicks
(app.events), so the reader site can write them while news.db stays read-only
for it. A like is anonymous: the visitor is the random id in the reader's
"lezer" cookie. One like per visitor per article per topic; liking again keeps
it, withdrawing deletes it.

People like an article with the thumbs up button on the reader's edition page
(POST /leuk), which also shows how many people liked it (counts).

The point is to learn which kinds of news readers like: tag_summary joins the
likes with the tags triage gave each article for that topic (admin page Likes).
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
        WHERE d.id = ? AND da.article_id = ? AND d.status = 'sent'
        """,
        (digest_id, article_id),
    ).fetchone()
    return row["topic_id"] if row else None


# --- the admin's Likes page: on a news.db connection with telemetry.db attached (db.attach_telemetry) ---

def tag_summary(conn: sqlite3.Connection, topic_id: int | None = None) -> list[sqlite3.Row]:
    """Per tag: how often it was in a sent edition, and the likes of those articles.

    "shown" is the number of (edition, article) pairs with the tag, so a tag's
    likes can be read against how often people saw it. Tags come from
    article_topics of the topic the article was liked in.
    """
    return conn.execute(
        """
        WITH shown AS (
            SELECT j.value AS tag, count(*) AS shown
            FROM digests d JOIN digest_articles da ON da.digest_id = d.id
            JOIN article_topics t ON t.article_id = da.article_id AND t.topic_id = d.topic_id, json_each(t.tags) j
            WHERE d.status = 'sent' AND (:topic IS NULL OR d.topic_id = :topic)
            GROUP BY j.value
        ), liked AS (
            SELECT j.value AS tag, count(DISTINCT l.article_id || '-' || l.topic_id) AS articles, count(*) AS likes
            FROM telemetry.likes l
            JOIN article_topics t ON t.article_id = l.article_id AND t.topic_id = l.topic_id, json_each(t.tags) j
            WHERE :topic IS NULL OR l.topic_id = :topic
            GROUP BY j.value
        )
        SELECT shown.tag, shown.shown, COALESCE(liked.articles, 0) AS articles, COALESCE(liked.likes, 0) AS likes
        FROM shown LEFT JOIN liked ON liked.tag = shown.tag
        ORDER BY likes DESC, shown.shown DESC, shown.tag
        """,
        {"topic": topic_id},
    ).fetchall()


def article_summary(conn: sqlite3.Connection, topic_id: int | None = None, limit: int = 100) -> list[sqlite3.Row]:
    """The liked articles, most recently liked first, with their number of likes."""
    return conn.execute(
        """
        SELECT a.id, a.title, tp.name AS topic, t.tags, count(*) AS likes, max(l.updated_at) AS last_like
        FROM telemetry.likes l JOIN articles a ON a.id = l.article_id JOIN topics tp ON tp.id = l.topic_id
        LEFT JOIN article_topics t ON t.article_id = l.article_id AND t.topic_id = l.topic_id
        WHERE :topic IS NULL OR l.topic_id = :topic
        GROUP BY l.article_id, l.topic_id
        ORDER BY last_like DESC LIMIT :limit
        """,
        {"topic": topic_id, "limit": limit},
    ).fetchall()


def totals(conn: sqlite3.Connection, topic_id: int | None = None) -> sqlite3.Row:
    """Number of likes and of people (browsers) who liked something."""
    return conn.execute(
        "SELECT count(*) AS likes, count(DISTINCT visitor) AS people FROM telemetry.likes "
        "WHERE :topic IS NULL OR topic_id = :topic",
        {"topic": topic_id},
    ).fetchone()
