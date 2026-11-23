"""Readers' views and clicks, filed by the reader site in telemetry.db (digest_views, article_clicks, page_views).

A view is someone opening an edition; a click is someone following an
article link in it, from the site or the email, through the reader's
/lees/<edition>/<article> redirect. Like likes (app.likes), it is anonymous: the visitor
is the random id in the "lezer" cookie. The admin sets these against the
cost of each topic (app.costs). Views of the reader's own pages (the list of
nieuwsbrieven, /artikelen, /uitleg) go to page_views, by the same rules.

Not filed: bots (by user agent), HEAD requests, browsers that opted out
(/niet-meetellen, e.g. the admin's own), and clicks in editions that weren't
sent to anyone (a test send's links still redirect).
"""

import re
import sqlite3

from app import db

BOT = re.compile(r"bot|crawl|spider|slurp|preview|fetch|curl|wget|python|httpx|go-http|java/|headless|scan",
                 re.I)


def is_bot(user_agent: str | None) -> bool:
    """No user agent, or one that names a bot, crawler, link preview or script."""
    return not user_agent or bool(BOT.search(user_agent))


def record_view(telemetry: sqlite3.Connection, *, visitor: str, new_visitor: bool, topic_id: int, digest_id: int,
                via: str) -> None:
    """Someone opened an edition (digest_views)."""
    with telemetry:
        telemetry.execute(
            "INSERT INTO digest_views (at, visitor, new_visitor, topic_id, digest_id, via) VALUES (?, ?, ?, ?, ?, ?)",
            (db.utc_now(), visitor, int(new_visitor), topic_id, digest_id, via),
        )


def record_click(telemetry: sqlite3.Connection, *, visitor: str, new_visitor: bool, topic_id: int, digest_id: int,
                 article_id: int, position: int, via: str) -> None:
    """Someone followed an article link of an edition (article_clicks)."""
    with telemetry:
        telemetry.execute(
            """
            INSERT INTO article_clicks (at, visitor, new_visitor, topic_id, digest_id, article_id, position, via)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (db.utc_now(), visitor, int(new_visitor), topic_id, digest_id, article_id, position, via),
        )


# The reader's own pages that are counted (page_views), by the name filed.
PAGES = ("nieuwsbrieven", "artikelen", "uitleg")


def record_page(telemetry: sqlite3.Connection, page: str, *, visitor: str, new_visitor: bool) -> None:
    """A view of one of the reader's PAGES (not an edition: those are digest_views)."""
    with telemetry:
        telemetry.execute("INSERT INTO page_views (at, page, visitor, new_visitor) VALUES (?, ?, ?, ?)",
                          (db.utc_now(), page, visitor, int(new_visitor)))


def edition_links(conn: sqlite3.Connection, digest_id: int) -> dict[str, int]:
    """{URL as written in the edition's Markdown: article id} for the articles of an edition.

    app.digest.validate writes final_url, else url, for each article:ID link. The reader site
    and the email point these links at /lees (and the reader adds the like buttons by them).
    """
    rows = conn.execute(
        """
        SELECT a.id, COALESCE(a.final_url, a.url) AS link FROM digest_articles da
        JOIN articles a ON a.id = da.article_id WHERE da.digest_id = ?
        """,
        (digest_id,),
    )
    return {r["link"]: r["id"] for r in rows}


def link_target(conn: sqlite3.Connection, digest_id: int, article_id: int) -> sqlite3.Row | None:
    """Where /lees/<digest>/<article> goes: the article's URL as linked in the edition (final_url, else url),
    with the edition's topic, the article's position, and whether the edition went to anyone.

    None if the article isn't in that edition, so the redirect can't be pointed anywhere else.
    """
    return conn.execute(
        """
        SELECT COALESCE(a.final_url, a.url) AS url, d.topic_id, da.position,
               d.sent_at IS NOT NULL AS sent
        FROM digest_articles da
        JOIN digests d ON d.id = da.digest_id
        JOIN articles a ON a.id = da.article_id
        WHERE da.digest_id = ? AND da.article_id = ?
        """,
        (digest_id, article_id),
    ).fetchone()
