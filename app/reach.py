"""Who read what: the views, clicks and likes in telemetry.db (app.events, app.likes), counted for the admin.

Editions' views are in digest_views, their articles' clicks in article_clicks.

Views of the reader's own pages (page_views) are counted apart (page_views below): they belong to no topic,
and a visitor of only those pages isn't a reader of any edition.

Run these on a news.db connection with telemetry.db attached (app.db.attach_telemetry).

Counting rules:
- a view is one visitor opening one edition on one day (reloads count once);
- a click is one visitor following one article of one edition (once, however often);
- a reader is a visitor with at least one view or counted click;
- an automatic visitor is left out entirely (its views, clicks and page views):
  one that arrived without a cookie together with at least BURST_SIZE - 1 other
  new visitors (their first hits within BURST_SECONDS of each other), and did
  nothing more than ONE_OFF_SECONDS after it arrived. Mail scanners such as
  Microsoft Safe Links follow every link of an email at once when it is sent,
  and check a link again (from several machines at once) when someone opens
  it; some of them keep the cookie for a few links, but do all of it within a
  second or two. A person who happens to arrive in such a burst reads on (a
  click takes them longer than ONE_OFF_SECONDS) or comes back, and so still
  counts; only one who opens a single page at that very moment is left out too.
"""

import json
import sqlite3
from collections import defaultdict

from app.events import PAGES

BURST_SECONDS = 10
BURST_SIZE = 3
ONE_OFF_SECONDS = 20

# The automatic visitors ("automated"), over all time: whether a visitor is one doesn't depend on the period.
# "span" is every visitor's first and last hit, and whether it arrived without a cookie (any_new).
AUTOMATED = f"""
    hits AS (
        SELECT visitor, at, new_visitor FROM telemetry.digest_views
        UNION ALL SELECT visitor, at, new_visitor FROM telemetry.article_clicks
        UNION ALL SELECT visitor, at, new_visitor FROM telemetry.page_views
    ),
    span AS (SELECT visitor, min(at) AS first, max(at) AS last, max(new_visitor) AS any_new FROM hits GROUP BY visitor),
    automated AS (
        SELECT s.visitor FROM span s
        WHERE s.any_new = 1
          AND (julianday(s.last) - julianday(s.first)) * 86400 <= {ONE_OFF_SECONDS}
          AND (SELECT count(*) FROM span o
               WHERE o.any_new = 1 AND o.visitor != s.visitor
                 AND abs(julianday(o.first) - julianday(s.first)) * 86400 <= {BURST_SECONDS}) >= {BURST_SIZE - 1}
    )
"""

# The period's views and clicks as one list ("counted", with kind = view | click), without the automatic
# visitors'. :since is ISO-8601 UTC, or NULL for all time.
EVENTS = f"""
    WITH {AUTOMATED},
    v AS (SELECT * FROM telemetry.digest_views
          WHERE (:since IS NULL OR at >= :since) AND visitor NOT IN (SELECT visitor FROM automated)),
    c AS (SELECT * FROM telemetry.article_clicks
          WHERE (:since IS NULL OR at >= :since) AND visitor NOT IN (SELECT visitor FROM automated)),
    counted AS (
        SELECT 'view' AS kind, at, visitor, topic_id, digest_id, NULL AS article_id FROM v
        UNION ALL
        SELECT 'click', at, visitor, topic_id, digest_id, article_id FROM c
    )
"""

COUNTS = """
    count(DISTINCT CASE WHEN kind = 'view' THEN visitor || ':' || digest_id || ':' || substr(at, 1, 10) END) AS views,
    count(DISTINCT CASE WHEN kind = 'click' THEN visitor || ':' || digest_id || ':' || article_id END) AS clicks,
    count(DISTINCT visitor) AS readers
"""


def _params(since: str | None) -> dict:
    return {"since": since}


def totals(conn: sqlite3.Connection, since: str | None) -> dict:
    """Views, clicks and readers over all topics, and the automatic visitors left out (seen in the period)."""
    row = conn.execute(f"""{EVENTS} SELECT {COUNTS},
                           (SELECT count(*) FROM automated JOIN span USING (visitor)
                            WHERE :since IS NULL OR span.last >= :since) AS automated_visitors
                           FROM counted""", _params(since)).fetchone()
    return dict(row)


def per_topic(conn: sqlite3.Connection, since: str | None) -> dict[int, dict]:
    """{topic_id: {views, clicks, readers}}."""
    rows = conn.execute(f"{EVENTS} SELECT topic_id, {COUNTS} FROM counted GROUP BY topic_id", _params(since))
    return {r["topic_id"]: dict(r) for r in rows}


def per_edition(conn: sqlite3.Connection, topic_id: int | None = None) -> dict[int, dict]:
    """{digest_id: {views, clicks, readers}}, all time; one topic's editions, or all."""
    rows = conn.execute(f"{EVENTS} SELECT digest_id, {COUNTS} FROM counted "
                        "WHERE :topic IS NULL OR topic_id = :topic GROUP BY digest_id",
                        _params(None) | {"topic": topic_id})
    return {r["digest_id"]: dict(r) for r in rows}


def per_week(conn: sqlite3.Connection, since: str | None, topic_ids: list[int] | None = None) -> dict[str, dict]:
    """{Monday of the week (YYYY-MM-DD): {views, clicks, readers}}; over the given topics, or all.

    readers are distinct over those topics together: a visitor of two topics is one reader.
    """
    rows = conn.execute(f"{EVENTS} SELECT date(at, '-6 days', 'weekday 1') AS week, {COUNTS} FROM counted "
                        "WHERE :topics IS NULL OR topic_id IN (SELECT value FROM json_each(:topics)) "
                        "GROUP BY week", _params(since) | {"topics": None if topic_ids is None else json.dumps(topic_ids)})
    return {r["week"]: dict(r) for r in rows}


def per_article(conn: sqlite3.Connection) -> dict[int, dict]:
    """{article_id: {clicks, likes}}, all time, over all topics. (Views are of editions, not articles.)"""
    articles: dict[int, dict] = defaultdict(lambda: {"clicks": 0, "likes": 0})
    rows = conn.execute(f"{EVENTS} SELECT article_id, {COUNTS} FROM counted WHERE kind = 'click' GROUP BY article_id",
                        _params(None))
    for r in rows:
        articles[r["article_id"]]["clicks"] = r["clicks"]
    for r in conn.execute("SELECT article_id, count(*) AS n FROM telemetry.likes GROUP BY article_id"):
        articles[r["article_id"]]["likes"] = r["n"]
    return articles


def likes_per_edition(conn: sqlite3.Connection, topic_id: int | None = None) -> dict[int, int]:
    """{digest_id: likes cast in that edition}; one topic's editions, or all."""
    rows = conn.execute("SELECT digest_id, count(*) AS n FROM telemetry.likes "
                        "WHERE :topic IS NULL OR topic_id = :topic GROUP BY digest_id", {"topic": topic_id})
    return defaultdict(int, {r["digest_id"]: r["n"] for r in rows})


def likes_per_topic(conn: sqlite3.Connection, since: str | None = None) -> dict[int, int]:
    """{topic_id: likes} cast since `since` (None = all time)."""
    rows = conn.execute("SELECT topic_id, count(*) AS n FROM telemetry.likes "
                        "WHERE :since IS NULL OR created_at >= :since GROUP BY topic_id", {"since": since})
    return defaultdict(int, {r["topic_id"]: r["n"] for r in rows})


def page_views(conn: sqlite3.Connection, since: str | None) -> dict[str, dict]:
    """{page: {views, visitors}} for the reader's own pages (app.events.PAGES), each of them.

    A view is one visitor opening one page on one day (reloads count once), as for editions.
    """
    rows = conn.execute(
        f"""
        WITH {AUTOMATED}
        SELECT page, count(DISTINCT visitor || ':' || substr(at, 1, 10)) AS views, count(DISTINCT visitor) AS visitors
        FROM telemetry.page_views
        WHERE (:since IS NULL OR at >= :since) AND visitor NOT IN (SELECT visitor FROM automated)
        GROUP BY page
        """,
        {"since": since},
    )
    found = {r["page"]: {"views": r["views"], "visitors": r["visitors"]} for r in rows}
    return {page: found.get(page, {"views": 0, "visitors": 0}) for page in PAGES}


def traffic_per_week(conn: sqlite3.Connection, since: str | None) -> dict[str, dict]:
    """{Monday of the week: {visitors, page_views, views, clicks}}, over the whole reader site.

    views and clicks are the editions' (as per_week), page_views the reader's own pages' (as page_views),
    and visitors everyone with any of them: here, unlike for a topic, a visitor of only the pages counts.
    """
    rows = conn.execute(
        f"""{EVENTS},
        pages AS (SELECT at, visitor, page FROM telemetry.page_views
                  WHERE (:since IS NULL OR at >= :since) AND visitor NOT IN (SELECT visitor FROM automated)),
        everyone AS (SELECT at, visitor FROM counted UNION ALL SELECT at, visitor FROM pages)
        SELECT week, sum(visitors) AS visitors, sum(page_views) AS page_views, sum(views) AS views,
               sum(clicks) AS clicks
        FROM (
            SELECT date(at, '-6 days', 'weekday 1') AS week, count(DISTINCT visitor) AS visitors,
                   0 AS page_views, 0 AS views, 0 AS clicks FROM everyone GROUP BY week
            UNION ALL
            SELECT date(at, '-6 days', 'weekday 1'), 0,
                   count(DISTINCT visitor || ':' || page || ':' || substr(at, 1, 10)), 0, 0 FROM pages GROUP BY 1
            UNION ALL
            SELECT date(at, '-6 days', 'weekday 1'), 0, 0,
                   count(DISTINCT CASE WHEN kind = 'view' THEN visitor || ':' || digest_id || ':' || substr(at, 1, 10) END),
                   count(DISTINCT CASE WHEN kind = 'click' THEN visitor || ':' || digest_id || ':' || article_id END)
            FROM counted GROUP BY 1
        )
        GROUP BY week
        """,
        _params(since),
    )
    return {r["week"]: dict(r) for r in rows}


# The same counts per article as SQL expressions on articles "a", for sorting a list of articles in the
# database (the admin's Articles page). They need telemetry.db attached; the rules are the ones above
# (the automatic visitors are found once per query: that subquery doesn't depend on the article).
ARTICLE_CLICKS = f"""(
    SELECT count(DISTINCT c.visitor || ':' || c.digest_id) FROM telemetry.article_clicks c
    WHERE c.article_id = a.id AND c.visitor NOT IN (WITH {AUTOMATED} SELECT visitor FROM automated))"""
ARTICLE_LIKES = "(SELECT count(*) FROM telemetry.likes l WHERE l.article_id = a.id)"
