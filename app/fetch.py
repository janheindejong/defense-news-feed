"""Stage 1: sync topics and feeds from config/ and store new articles.

The feeds are the shared config/feeds.md plus the feeds.md of each active topic.
"""

import calendar
import hashlib
import html
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx

from app import topics
from app.db import to_iso, utc_now
from app.feeds import Feed, load_all_feeds

log = logging.getLogger(__name__)

USER_AGENT = "defense-news-digest/0.1 (internal weekly newsletter)"
TIMEOUT = 20.0
# Skip entries older than this, so a first run doesn't pull in months of backlog.
MAX_AGE_DAYS = 14

TRACKING_PARAMS = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|ref|cmpid)$", re.I)


def run(conn: sqlite3.Connection) -> dict:
    configured = topics.load_topics()
    topics.sync_topics(conn, configured)
    sync_sources(conn, load_all_feeds([t for t in configured if t.active]))

    sources = conn.execute("SELECT id, name, url FROM sources WHERE active = 1 ORDER BY id").fetchall()
    stats = {"feeds": len(sources), "feeds_failed": 0, "entries": 0, "new_articles": 0}

    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True) as client:
        for source in sources:
            try:
                entries, inserted = fetch_source(conn, client, source)
            except Exception as e:
                log.warning("%s: %s", source["name"], e)
                stats["feeds_failed"] += 1
                with conn:
                    conn.execute("UPDATE sources SET last_error = ? WHERE id = ?", (str(e), source["id"]))
                continue

            log.info("%s: %d entries, %d new", source["name"], entries, inserted)
            stats["entries"] += entries
            stats["new_articles"] += inserted

    return stats


def sync_sources(conn: sqlite3.Connection, feeds: list[Feed]) -> None:
    """Make the sources table match the feed files. Removed feeds are deactivated, not deleted."""
    topic_ids = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM topics")}
    with conn:
        for feed in feeds:
            conn.execute(
                """
                INSERT INTO sources (name, url, notes, topic_id) VALUES (?, ?, ?, ?)
                ON CONFLICT (url) DO UPDATE SET name = excluded.name, notes = excluded.notes,
                                                topic_id = excluded.topic_id, active = 1
                """,
                (feed.name, feed.url, feed.notes, topic_ids.get(feed.topic)),
            )
        urls = [f.url for f in feeds]
        conn.execute(
            f"UPDATE sources SET active = 0 WHERE url NOT IN ({','.join('?' * len(urls))})",
            urls,
        )


def fetch_source(conn: sqlite3.Connection, client: httpx.Client, source: sqlite3.Row) -> tuple[int, int]:
    """Fetch one feed and insert its new entries. Returns (entries seen, articles inserted)."""
    response = client.get(source["url"])
    response.raise_for_status()

    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"unparseable feed: {parsed.bozo_exception}")

    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    inserted = 0

    with conn:
        for entry in parsed.entries:
            url = entry.get("link")
            title = clean_text(entry.get("title", ""))
            if not url or not title:
                continue

            published = entry_datetime(entry)
            if published and published < cutoff:
                continue

            cursor = conn.execute(
                """
                INSERT INTO articles (source_id, url, url_hash, title, published_at, rss_summary)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (url_hash) DO NOTHING
                """,
                (
                    source["id"],
                    url,
                    url_hash(url),
                    title,
                    to_iso(published) if published else None,
                    clean_text(entry.get("summary", "")) or None,
                ),
            )
            inserted += cursor.rowcount

        conn.execute(
            "UPDATE sources SET last_fetched_at = ?, last_error = NULL WHERE id = ?",
            (utc_now(), source["id"]),
        )

    return len(parsed.entries), inserted


def normalize_url(url: str) -> str:
    """Canonical form used for deduplication: lowercase host, no fragment, no tracking params."""
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not TRACKING_PARAMS.match(k)])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode()).hexdigest()


def entry_datetime(entry) -> datetime | None:
    # feedparser gives UTC struct_time values.
    struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if not struct:
        return None
    return datetime.fromtimestamp(calendar.timegm(struct), tz=timezone.utc)


def clean_text(value: str) -> str:
    """Strip HTML tags and collapse whitespace (RSS titles/summaries often contain markup)."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", value))
    return re.sub(r"\s+", " ", text).strip()
