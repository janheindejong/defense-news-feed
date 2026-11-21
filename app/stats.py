"""How much went into an edition: the numbers shown below it on the reader site
and at the bottom of the email (gescand, geselecteerd, volledig gelezen, bronnen).
"""

import sqlite3
from datetime import datetime
from urllib.parse import urlsplit

# An article counts as chosen for a topic when the topic selected it or it was
# included by hand, and it wasn't excluded by hand. (web.common uses the same.)
WANTED = "COALESCE(t.override, t.status) IN ('selected', 'include')"

# Editions written before the digest stage recorded digests.articles_read gave
# the model the full texts of (at most) this many selected articles.
LEGACY_MAX_ARTICLES = 20


def publisher(url: str, final_url: str | None, title: str) -> str:
    """The news site an article came from: its web address, or for an unresolved
    Google News link the publisher name Google puts at the end of the title."""
    host = urlsplit(final_url or url).hostname or ""
    if host == "news.google.com" and " - " in title:
        return title.rsplit(" - ", 1)[1].strip().lower()
    return host.removeprefix("www.")


def edition_stats(conn: sqlite3.Connection, topic_id: int, period_start: str, period_end: str,
                  articles_read: int | None, model_used: str | None) -> dict:
    """The numbers for one edition (period_start/end as stored in digests):

    - scanned: articles of the period that this newsletter scored (title and snippet);
    - selected: those it selected (or were included by hand): their summaries went to the model;
    - read: articles whose full text the model read to write it (see legacy_read for older editions);
    - sources: distinct news sites among the scanned articles.
    """
    rows = conn.execute(
        f"""
        SELECT a.url, a.final_url, a.title, a.status, a.published_at, a.full_text IS NOT NULL AS has_text,
               t.score, t.override, {WANTED} AS wanted
        FROM article_topics t JOIN articles a ON a.id = t.article_id
        WHERE t.topic_id = ?
          AND COALESCE(a.published_at, a.fetched_at) >= ? AND COALESCE(a.published_at, a.fetched_at) < ?
        """,
        (topic_id, period_start, period_end),
    ).fetchall()
    read = articles_read
    if read is None:
        read = 0 if model_used is None else legacy_read(rows, period_start)
    return {"scanned": len(rows), "selected": sum(r["wanted"] for r in rows), "read": read,
            "sources": len({publisher(r["url"], r["final_url"], r["title"]) for r in rows})}


def legacy_read(rows: list[sqlite3.Row], period_start: str) -> int:
    """Full texts read for an edition from before articles_read was recorded: the
    digest stage then took the first LEGACY_MAX_ARTICLES downloaded (or failed)
    selected articles, hand-included first, then by score and date, without
    those whose URL is dated before the period, and read the ones with a text."""
    from app.digest import url_date  # app.digest imports app.mailer, which imports this module

    start = datetime.fromisoformat(period_start.replace("Z", "+00:00")).date()
    rows = [r for r in rows if r["wanted"] and r["status"] in ("extracted", "failed")]
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    rows.sort(key=lambda r: (r["override"] != "include", -r["score"]))
    rows = [r for r in rows if not ((d := url_date(r["final_url"] or r["url"])) and d < start)]
    return sum(r["has_text"] for r in rows[:LEGACY_MAX_ARTICLES])


def number_nl(value: int) -> str:
    """1240 → "1.240" (Dutch thousands separator)."""
    return f"{value:,}".replace(",", ".")
