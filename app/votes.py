"""Readers' likes (a thumbs up) on the articles in a sent edition.

Votes are in their own database, data/votes.db (schema in db/votes/), so the
reader site can write them while news.db stays read-only for it. A vote is
anonymous: the voter is a random id from a cookie in the reader's browser.
One vote per voter per article per topic; voting again replaces it.

People vote with the thumbs up button on the reader's edition page (POST /stem),
which also shows how many people liked the article (likes). The table still
allows -1 (thumbs down) and has a "via" column, both from an earlier version
with a thumbs down and vote links in the email; new votes are always 1 via
'site'. Old -1 votes count in the admin's overview, not as likes.

The point is to learn which kinds of news readers like: tag_summary joins the
votes with the tags triage gave each article for that topic.
"""

import sqlite3
from pathlib import Path

from app import db

# The words in the reader's form (Dutch) → the stored value. "geen" withdraws a like.
VALUES = {"op": 1, "geen": 0}


def cast(votes: sqlite3.Connection, *, voter: str, article_id: int, topic_id: int, digest_id: int,
         vote: int) -> None:
    """Store, change or (vote 0) withdraw a voter's vote on an article in a topic."""
    if vote not in (-1, 0, 1):
        raise ValueError(f"bad vote {vote!r}")
    with votes:
        if vote == 0:
            votes.execute("DELETE FROM votes WHERE voter = ? AND article_id = ? AND topic_id = ?",
                          (voter, article_id, topic_id))
            return
        now = db.utc_now()
        votes.execute(
            """
            INSERT INTO votes (voter, article_id, topic_id, digest_id, vote, via, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'site', ?, ?)
            ON CONFLICT (voter, article_id, topic_id) DO UPDATE SET
                vote = excluded.vote, digest_id = excluded.digest_id, updated_at = excluded.updated_at
            """,
            (voter, article_id, topic_id, digest_id, vote, now, now),
        )


def voter_votes(votes: sqlite3.Connection, voter: str, topic_id: int) -> dict[int, int]:
    """{article_id: 1 | -1} for one voter in one topic."""
    rows = votes.execute("SELECT article_id, vote FROM votes WHERE voter = ? AND topic_id = ?", (voter, topic_id))
    return {r["article_id"]: r["vote"] for r in rows}


def likes(votes: sqlite3.Connection, topic_id: int, article_id: int | None = None) -> dict[int, int]:
    """{article_id: number of thumbs up} in one topic (all its editions), or for one article."""
    rows = votes.execute(
        "SELECT article_id, count(*) AS n FROM votes WHERE topic_id = ? AND vote = 1 "
        "AND (? IS NULL OR article_id = ?) GROUP BY article_id",
        (topic_id, article_id, article_id),
    )
    return {r["article_id"]: r["n"] for r in rows}


def edition_article(conn: sqlite3.Connection, digest_id: int, article_id: int) -> int | None:
    """The topic id if the article is in that sent edition (so it can be voted on), else None."""
    row = conn.execute(
        """
        SELECT d.topic_id FROM digests d JOIN digest_articles da ON da.digest_id = d.id
        WHERE d.id = ? AND da.article_id = ? AND d.status = 'sent'
        """,
        (digest_id, article_id),
    ).fetchone()
    return row["topic_id"] if row else None


def edition_links(conn: sqlite3.Connection, digest_id: int) -> dict[str, int]:
    """{URL as written in the edition's Markdown: article id} for the articles of an edition.

    app.digest.validate writes final_url, else url, for each article:ID link.
    """
    rows = conn.execute(
        """
        SELECT a.id, COALESCE(a.final_url, a.url) AS link FROM digest_articles da
        JOIN articles a ON a.id = da.article_id WHERE da.digest_id = ?
        """,
        (digest_id,),
    )
    return {r["link"]: r["id"] for r in rows}


def available(news_path: Path) -> bool:
    return db.votes_path(news_path).exists()


def attach(conn: sqlite3.Connection, news_path: Path) -> None:
    """Make votes.db readable as schema "v" on a news.db connection (read-only), for joins."""
    path = db.votes_path(news_path)
    conn.execute("ATTACH DATABASE ? AS v", (f"file:{path}?mode=ro",))
    version = conn.execute("PRAGMA v.user_version").fetchone()[0]
    if version != db.VOTES_SCHEMA_VERSION:
        conn.execute("DETACH DATABASE v")
        raise db.SchemaError(f"votes.db is at schema version {version}, code expects "
                             f"{db.VOTES_SCHEMA_VERSION}. Apply the missing files with db/migrate.sh.")


def tag_summary(conn: sqlite3.Connection, topic_id: int | None = None) -> list[sqlite3.Row]:
    """Per tag: how often it was in a sent edition, and the votes on those articles.

    Needs attach() first. "shown" is the number of (edition, article) pairs with
    the tag, so a tag's votes can be read against how often people saw it. Tags
    come from article_topics of the topic the vote was cast in.
    """
    return conn.execute(
        """
        WITH shown AS (
            SELECT j.value AS tag, count(*) AS shown
            FROM digests d JOIN digest_articles da ON da.digest_id = d.id
            JOIN article_topics t ON t.article_id = da.article_id AND t.topic_id = d.topic_id, json_each(t.tags) j
            WHERE d.status = 'sent' AND (:topic IS NULL OR d.topic_id = :topic)
            GROUP BY j.value
        ), voted AS (
            SELECT j.value AS tag, count(DISTINCT vt.article_id || '-' || vt.topic_id) AS articles,
                   sum(vt.vote = 1) AS up, sum(vt.vote = -1) AS down
            FROM v.votes vt
            JOIN article_topics t ON t.article_id = vt.article_id AND t.topic_id = vt.topic_id, json_each(t.tags) j
            WHERE :topic IS NULL OR vt.topic_id = :topic
            GROUP BY j.value
        )
        SELECT shown.tag, shown.shown, COALESCE(voted.articles, 0) AS articles,
               COALESCE(voted.up, 0) AS up, COALESCE(voted.down, 0) AS down,
               COALESCE(voted.up, 0) - COALESCE(voted.down, 0) AS net
        FROM shown LEFT JOIN voted ON voted.tag = shown.tag
        ORDER BY net DESC, up DESC, shown.shown DESC, shown.tag
        """,
        {"topic": topic_id},
    ).fetchall()


def article_summary(conn: sqlite3.Connection, topic_id: int | None = None, limit: int = 100) -> list[sqlite3.Row]:
    """The voted articles, most recently voted first, with their up and down counts. Needs attach()."""
    return conn.execute(
        """
        SELECT a.id, a.title, tp.name AS topic, t.tags, sum(vt.vote = 1) AS up, sum(vt.vote = -1) AS down,
               max(vt.updated_at) AS last_vote
        FROM v.votes vt JOIN articles a ON a.id = vt.article_id JOIN topics tp ON tp.id = vt.topic_id
        LEFT JOIN article_topics t ON t.article_id = vt.article_id AND t.topic_id = vt.topic_id
        WHERE :topic IS NULL OR vt.topic_id = :topic
        GROUP BY vt.article_id, vt.topic_id
        ORDER BY last_vote DESC LIMIT :limit
        """,
        {"topic": topic_id, "limit": limit},
    ).fetchall()


def totals(conn: sqlite3.Connection, topic_id: int | None = None) -> sqlite3.Row:
    """Number of votes and voters, and the ups and downs. Needs attach()."""
    return conn.execute(
        """
        SELECT count(*) AS votes, count(DISTINCT voter) AS voters,
               COALESCE(sum(vote = 1), 0) AS up, COALESCE(sum(vote = -1), 0) AS down
        FROM v.votes WHERE :topic IS NULL OR topic_id = :topic
        """,
        {"topic": topic_id},
    ).fetchone()
