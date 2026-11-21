"""Reader site (Dutch): the editions of each news feed (topic) and an overview
of the articles the feeds selected, with filters.

Run locally:
    .venv/bin/uvicorn web.reader.app:app --host 127.0.0.1 --port 8000

Words on this site: a "nieuwsbrief" is a topic from config/topics.md, an
"editie" is one weekly digest of it. The URLs and code still say "nieuwsfeed"
(/nieuwsfeeds/<slug>): links already sent around keep working.

Read-only by construction: the database is opened with mode=ro and there are no
write routes. It never shows full article text (copyright): only title, source,
date, our summary, feed scores, and a link to the publisher. Draft digests and
rejected articles are not shown.
"""

import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.digest import format_period, url_date
from web import common

HERE = Path(__file__).resolve().parent
SITE_NAME = "AI Nieuws Analist"
NAV = [("/nieuwsfeeds", "Nieuwsbrieven"), ("/artikelen", "Artikelen")]
# "Abonneren" opens an email to this address with the chosen feeds (mailto:, the site itself stores nothing).
SUBSCRIBE_EMAIL = "janhein.dejong@tno.nl"
# Editions written before the digest stage recorded digests.articles_read gave
# the model the full texts of (at most) this many selected articles.
LEGACY_MAX_ARTICLES = 20

templates = common.templates(HERE)
app = FastAPI(title=SITE_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=common.STATIC_DIR), name="static")
get_db = common.connection(readonly=True)


def page(request: Request, name: str, active: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {
        "site_name": SITE_NAME, "site_tag": None, "nav": NAV, "active": active, "lang": "nl",
        "stylesheets": ["reader.css"], "scripts": ["reader.js"], "home_url": "/nieuwsfeeds", **context})


# --- data -------------------------------------------------------------------------

def edition_info(row: sqlite3.Row) -> dict:
    """A sent digest as an edition: headline, body, week number and Dutch period."""
    item = dict(row)
    item["headline"], item["body"] = common.split_digest(row["body_md"])
    start, end = common.parse_iso(row["period_start"]), common.parse_iso(row["period_end"])
    item["week"] = end.isocalendar().week if end else None
    item["period"] = format_period(start, end) if start and end else ""
    return item


def editions(conn: sqlite3.Connection, topic_id: int) -> list[dict]:
    """Sent digests of one feed, newest first. Drafts may still change or never go out."""
    rows = conn.execute(
        """
        SELECT id, created_at, period_start, period_end, subject, body_md, model_used, articles_read FROM digests
        WHERE topic_id = ? AND status = 'sent' ORDER BY created_at DESC, id DESC
        """,
        (topic_id,),
    ).fetchall()
    return [edition_info(r) for r in rows]


def publisher(url: str, final_url: str | None, title: str) -> str:
    """The news site an article came from: its web address, or for an unresolved
    Google News link the publisher name Google puts at the end of the title."""
    host = urlsplit(final_url or url).hostname or ""
    if host == "news.google.com" and " - " in title:
        return title.rsplit(" - ", 1)[1].strip().lower()
    return host.removeprefix("www.")


def edition_stats(conn: sqlite3.Connection, topic_id: int, edition: dict) -> dict:
    """How much went into an edition, for the strip below it:

    - scanned: articles of the edition's period that this newsletter scored (title and snippet);
    - selected: those it selected (or were included by hand): their summaries went to the model;
    - read: articles whose full text the model read to write it (see legacy_read for older editions);
    - sources: distinct news sites among the scanned articles.
    """
    rows = conn.execute(
        f"""
        SELECT a.url, a.final_url, a.title, a.status, a.published_at, a.full_text IS NOT NULL AS has_text,
               t.score, t.override, {common.WANTED} AS wanted
        FROM article_topics t JOIN articles a ON a.id = t.article_id
        WHERE t.topic_id = ?
          AND COALESCE(a.published_at, a.fetched_at) >= ? AND COALESCE(a.published_at, a.fetched_at) < ?
        """,
        (topic_id, edition["period_start"], edition["period_end"]),
    ).fetchall()
    read = edition["articles_read"]
    if read is None:
        read = 0 if edition["model_used"] is None else legacy_read(rows, edition["period_start"])
    return {"scanned": len(rows), "selected": sum(r["wanted"] for r in rows), "read": read,
            "sources": len({publisher(r["url"], r["final_url"], r["title"]) for r in rows})}


def legacy_read(rows: list[sqlite3.Row], period_start: str) -> int:
    """Full texts read for an edition from before articles_read was recorded: the
    digest stage then took the first LEGACY_MAX_ARTICLES downloaded (or failed)
    selected articles, hand-included first, then by score and date, without
    those whose URL is dated before the period, and read the ones with a text."""
    start = common.parse_iso(period_start).date()
    rows = [r for r in rows if r["wanted"] and r["status"] in ("extracted", "failed")]
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    rows.sort(key=lambda r: (r["override"] != "include", -r["score"]))
    rows = [r for r in rows if not ((d := url_date(r["final_url"] or r["url"])) and d < start)]
    return sum(r["has_text"] for r in rows[:LEGACY_MAX_ARTICLES])


def feeds(conn: sqlite3.Connection) -> list[dict]:
    """Every active feed with its latest edition and number of editions, grouped per division."""
    result = []
    for t in common.topics(conn):
        items = editions(conn, t["id"])
        result.append({"topic": t, "latest": items[0] if items else None, "count": len(items)})
    return common.by_division(result, topic=lambda item: item["topic"])


def feed_or_404(conn: sqlite3.Connection, slug: str) -> sqlite3.Row:
    # Inactive feeds aren't listed, but their editions stay reachable by URL.
    topic = next((t for t in common.topics(conn, include_inactive=True) if t["slug"] == slug), None)
    if topic is None:
        raise HTTPException(404, "Deze nieuwsbrief bestaat niet.")
    return topic


# --- pages ------------------------------------------------------------------------

@app.get("/")
def home():
    # There is no separate overview page: the site opens on the news feeds.
    return RedirectResponse("/nieuwsfeeds", status_code=302)


@app.get("/nieuwsfeeds", response_class=HTMLResponse)
def feed_list(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    return page(request, "feeds.html", "/nieuwsfeeds", groups=feeds(conn))


@app.get("/nieuwsfeeds/{slug}", response_class=HTMLResponse)
def feed(request: Request, slug: str, conn: sqlite3.Connection = Depends(get_db)):
    topic = feed_or_404(conn, slug)
    items = editions(conn, topic["id"])
    return feed_page(request, conn, topic, items, items[0] if items else None)


@app.get("/nieuwsfeeds/{slug}/{edition_id}", response_class=HTMLResponse)
def edition(request: Request, slug: str, edition_id: int, conn: sqlite3.Connection = Depends(get_db)):
    topic = feed_or_404(conn, slug)
    items = editions(conn, topic["id"])
    current = next((e for e in items if e["id"] == edition_id), None)
    if current is None:
        raise HTTPException(404, "Deze editie bestaat niet (meer).")
    return feed_page(request, conn, topic, items, current)


def feed_page(request: Request, conn: sqlite3.Connection, topic, items: list[dict],
              current: dict | None) -> HTMLResponse:
    index = items.index(current) if current else 0
    return page(
        request, "feed.html", "/nieuwsfeeds", topic=topic, editions=items, current=current,
        stats=edition_stats(conn, topic["id"], current) if current else None,
        newer=items[index - 1] if current and index > 0 else None,
        older=items[index + 1] if current and index + 1 < len(items) else None,
    )


@app.get("/artikelen", response_class=HTMLResponse)
def articles(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    f = common.ArticleFilter.from_query(request.query_params)
    f.status = f.verdict = ""  # admin-only filters
    result = common.find_articles(conn, f, public=True)
    context = {"f": f, "params": f.as_params(), "result": result}
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "results":
        return templates.TemplateResponse(request, "_article_results.html", context)
    options = common.filter_options(conn, f, lambda d: f"Laatste {d} dagen", "Alles")
    return page(request, "articles.html", "/artikelen", options=options, **context)


@app.get("/abonneren", response_class=HTMLResponse)
def subscribe(request: Request, nieuwsfeed: str = "", conn: sqlite3.Connection = Depends(get_db)):
    """The feeds to choose from for a subscription request: the pop-up's content (htmx), else a page."""
    context = {"groups": common.by_division(common.topics(conn)), "chosen": nieuwsfeed,
               "subscribe_email": SUBSCRIBE_EMAIL, "site_name": SITE_NAME}
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(request, "_subscribe.html", context)
    return page(request, "subscribe.html", "", **context)


# --- old URLs -----------------------------------------------------------------------

@app.get("/digests")
def old_digest_list(topic: str = ""):
    return RedirectResponse(f"/nieuwsfeeds/{topic}" if topic else "/nieuwsfeeds", status_code=301)


@app.get("/digests/{digest_id}")
def old_digest(digest_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT tp.slug FROM digests d JOIN topics tp ON tp.id = d.topic_id WHERE d.id = ? AND d.status = 'sent'",
        (digest_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Deze editie bestaat niet (meer).")
    return RedirectResponse(f"/nieuwsfeeds/{row['slug']}/{digest_id}", status_code=301)


@app.exception_handler(404)
def not_found(request: Request, exc):
    detail = getattr(exc, "detail", None)
    response = page(request, "404.html", "", message=detail if detail and detail != "Not Found" else
                    "Deze pagina bestaat niet.")
    response.status_code = 404
    return response


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
