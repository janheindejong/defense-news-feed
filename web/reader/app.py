"""Reader site (Dutch): the editions of each news feed (topic) and an overview
of the articles the feeds selected, with filters.

Run locally:
    .venv/bin/uvicorn web.reader.app:app --host 127.0.0.1 --port 8000

Words on this site: a "nieuwsbrief" is a topic from config/topics.md, an
"editie" is one weekly digest of it. The URLs and code still say "nieuwsfeed"
(/nieuwsfeeds/<slug>): links already sent around keep working.

Read-only by construction: news.db is opened with mode=ro. The only writes go
to the separate telemetry.db: a reader's like on an article in an edition (POST
/leuk, app.likes), and the anonymous views and clicks (app.events): opening an
edition, and following its article links through /lees/<edition>/<article>. It never shows full article text (copyright):
only title, source, date, our summary, feed scores, and a link to the
publisher. Draft digests and rejected articles are not shown.
"""

import html
import logging
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from markupsafe import Markup

from app import db, events, likes, stats
from app.digest import format_period
from web import common

HERE = Path(__file__).resolve().parent
SITE_NAME = "AI Nieuws Analist"
NAV = [("/nieuwsfeeds", "Nieuwsbrieven"), ("/artikelen", "Artikelen"), ("/uitleg", "Uitleg")]
# "Abonneren" opens an email to this address with the chosen feeds (mailto:, the site itself stores nothing).
SUBSCRIBE_EMAIL = "janhein.dejong@tno.nl"

log = logging.getLogger(__name__)
templates = common.templates(HERE)
app = FastAPI(title=SITE_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=common.STATIC_DIR), name="static")
get_db = common.connection(readonly=True)

# The anonymous visitor id (likes, views and clicks): a random string, kept for two years.
VISITOR_COOKIE = "lezer"
VISITOR_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
VISITOR_COOKIE_DAYS = 730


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
        WHERE topic_id = ? AND sent_at IS NOT NULL ORDER BY created_at DESC, id DESC
        """,
        (topic_id,),
    ).fetchall()
    return [edition_info(r) for r in rows]


def edition_stats(conn: sqlite3.Connection, topic_id: int, edition: dict) -> dict:
    """The numbers in the strip below an edition (app.stats, shared with the email)."""
    return stats.edition_stats(conn, topic_id, edition["period_start"], edition["period_end"],
                               edition["articles_read"], edition["model_used"])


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
    response = page(request, "feeds.html", "/nieuwsfeeds", groups=feeds(conn))
    track_page(request, response, "nieuwsbrieven")
    return response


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
    response = page(
        request, "feed.html", "/nieuwsfeeds", topic=topic, editions=items, current=current,
        body=edition_body(request, conn, topic["id"], current) if current else "",
        stats=edition_stats(conn, topic["id"], current) if current else None,
        newer=items[index - 1] if current and index > 0 else None,
        older=items[index + 1] if current and index + 1 < len(items) else None,
    )
    if current:
        track(request, response, events.record_view, topic_id=topic["id"], digest_id=current["id"])
    return response


# --- views and clicks (app.events) ----------------------------------------------

# A browser with this cookie isn't counted (set on /niet-meetellen, e.g. by the admin for their own browsers).
OPT_OUT_COOKIE = "niet_tellen"


@app.get("/lees/{digest_id}/{article_id}")
def read_article(request: Request, digest_id: int, article_id: int, conn: sqlite3.Connection = Depends(get_db)):
    """An article link in an edition (site or email): count the click, then go to the publisher.

    The target comes from the database, so this can't be used to redirect anywhere else.
    """
    target = events.link_target(conn, digest_id, article_id)
    if target is None or not target["url"].startswith(("https://", "http://")):
        raise HTTPException(404, "Dit artikel staat niet in deze editie.")
    response = RedirectResponse(target["url"], status_code=302)
    if target["sent"]:  # a test send's links work, but aren't counted
        track(request, response, events.record_click, topic_id=target["topic_id"], digest_id=digest_id,
              article_id=article_id, position=target["position"])
    return response


def track(request: Request, response: Response, record, **fields) -> None:
    """File a view (events.record_view) or click (events.record_click) of an edition, giving the browser a
    lezer cookie if it has none yet."""
    via = "email" if request.query_params.get("bron") == "email" else "site"
    file_visit(request, response, record.__name__, lambda telemetry, visitor, new_visitor: record(
        telemetry, visitor=visitor, new_visitor=new_visitor, via=via, **fields))


def track_page(request: Request, response: Response, name: str) -> None:
    """File a view of one of the reader's own pages (page_views, events.PAGES); an htmx request isn't one."""
    if request.headers.get("HX-Request") == "true":
        return
    file_visit(request, response, name, lambda telemetry, visitor, new_visitor: events.record_page(
        telemetry, name, visitor=visitor, new_visitor=new_visitor))


def file_visit(request: Request, response: Response, what: str, write) -> None:
    """write(telemetry, visitor, new_visitor) for a counted visit, giving the browser a lezer cookie if it has none.

    Not counted: other methods than GET, bots, and browsers that opted out. Never breaks the page: without
    telemetry.db, or when the write fails, the visit just isn't counted.
    """
    if request.method != "GET" or events.is_bot(request.headers.get("user-agent")):
        return
    if request.cookies.get(OPT_OUT_COOKIE) == "1":
        return
    visitor = visitor_id(request)
    new_visitor = visitor is None
    if new_visitor:
        visitor = secrets.token_urlsafe(16)
        response.set_cookie(VISITOR_COOKIE, visitor, max_age=VISITOR_COOKIE_DAYS * 86400, httponly=True,
                            samesite="lax")
    if not db.telemetry_available(common.db_path()):
        return
    try:
        telemetry = db.connect_telemetry(common.db_path())
        try:
            write(telemetry, visitor, new_visitor)
        finally:
            telemetry.close()
    except (sqlite3.Error, db.SchemaError) as e:
        log.warning("%s not filed: %s", what, e)


@app.get("/niet-meetellen", response_class=HTMLResponse)
def opt_out(request: Request, uit: int = 0):
    """Stop (or, with ?uit=1, resume) counting this browser's views and clicks. Likes still count."""
    counting = bool(uit)
    response = page(request, "niet_meetellen.html", "", counting=counting)
    if counting:
        response.delete_cookie(OPT_OUT_COOKIE)
    else:
        response.set_cookie(OPT_OUT_COOKIE, "1", max_age=VISITOR_COOKIE_DAYS * 86400, httponly=True, samesite="lax")
    return response


def tracked_links(body: str, links: dict[str, int], digest_id: int) -> str:
    """Point the edition's article links at /lees/<edition>/<article>, so a click is counted."""
    def swap(match: re.Match) -> str:
        article_id = links.get(html.unescape(match[1]))
        return f'href="/lees/{digest_id}/{article_id}"' if article_id else match[0]
    return HREF.sub(swap, body)


HREF = re.compile(r'href="([^"]+)"')


# --- likes (app.likes) ------------------------------------------------------------

def visitor_id(request: Request) -> str | None:
    value = request.cookies.get(VISITOR_COOKIE, "")
    return value if VISITOR_ID.match(value) else None


def edition_body(request: Request, conn: sqlite3.Connection, topic_id: int, edition: dict) -> Markup:
    """The edition's text as HTML, with a like button (and the number of likes) after each top story and short item.

    Without telemetry.db (not created yet) the edition shows without buttons. The article links go
    through /lees, so clicks are counted (app.events).
    """
    body = common.render_markdown(edition["body"])
    links = events.edition_links(conn, edition["id"])
    if db.telemetry_available(common.db_path()):
        visitor = visitor_id(request)
        telemetry = db.connect_telemetry(common.db_path(), readonly=True)
        try:
            mine = likes.liked_by(telemetry, visitor, topic_id) if visitor else set()
            counts = likes.counts(telemetry, topic_id)
        finally:
            telemetry.close()
        body = add_like_buttons(body, links, edition["id"], mine, counts)
    # After the buttons: add_like_buttons finds the stories by their publisher links.
    return Markup(tracked_links(str(body), links, edition["id"]))


# A top story ("**Title** text with links", older editions "**[Title](url).** ...") and a
# short item ("- **[Title](url)**: ...") both start with bold text. The button goes at the
# end of that paragraph or item, for its first link: the story's main article.
ITEM_START = re.compile(r"<(p|li)><strong>")


def add_like_buttons(body: str, links: dict[str, int], digest_id: int, mine: set[int],
                     counts: dict[int, int]) -> Markup:
    """Insert _like.html at the end of each story or item that links an article of the edition (once per article)."""
    like_template = templates.env.get_template("_like.html")
    out, position, seen = [], 0, set()
    for match in ITEM_START.finditer(body):
        if match.start() < position:
            continue
        end = body.find(f"</{match[1]}>", match.end())
        if end < 0:
            continue
        first_link = HREF.search(body, match.end(), end)
        article_id = links.get(html.unescape(first_link[1])) if first_link else None
        if article_id is None or article_id in seen:
            continue
        seen.add(article_id)
        out += [body[position:end], like_template.render(digest_id=digest_id, article_id=article_id,
                                                         liked=article_id in mine,
                                                         count=counts.get(article_id, 0))]
        position = end
    out.append(body[position:])
    return Markup("".join(out))


@app.post("/leuk", response_class=HTMLResponse)
def like(request: Request, editie: int = Form(...), artikel: int = Form(...), waarde: str = Form(...),
         conn: sqlite3.Connection = Depends(get_db)):
    """Like ("op") or withdraw the like ("geen"); answers with the button in its new state and count (htmx).

    Only htmx requests: a page on another site can't add the HX-Request header,
    so it can't like something on someone's behalf.
    """
    if request.headers.get("HX-Request") != "true":
        return PlainTextResponse("Dit kan alleen via de knoppen op de site.", 403)
    if waarde not in likes.VALUES:
        return PlainTextResponse("Onbekende waarde.", 400)
    topic_id = likes.edition_article(conn, editie, artikel)
    if topic_id is None:
        return PlainTextResponse("Dit artikel staat niet in een verschenen editie.", 404)
    if not db.telemetry_available(common.db_path()):
        return PlainTextResponse("Dit is (nog) niet mogelijk.", 503)

    visitor = visitor_id(request) or secrets.token_urlsafe(16)
    telemetry = db.connect_telemetry(common.db_path())
    try:
        if waarde == "op":
            likes.like(telemetry, visitor=visitor, article_id=artikel, topic_id=topic_id, digest_id=editie)
        else:
            likes.unlike(telemetry, visitor=visitor, article_id=artikel, topic_id=topic_id)
        count = likes.counts(telemetry, topic_id, artikel).get(artikel, 0)
    finally:
        telemetry.close()
    response = templates.TemplateResponse(request, "_like.html", {
        "digest_id": editie, "article_id": artikel, "liked": waarde == "op", "count": count})
    response.set_cookie(VISITOR_COOKIE, visitor, max_age=VISITOR_COOKIE_DAYS * 86400, httponly=True, samesite="lax")
    return response


@app.get("/artikelen", response_class=HTMLResponse)
def articles(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    f = common.ArticleFilter.from_query(request.query_params)
    f.status = ""  # admin-only filter
    if f.verdict != "selected":  # the reader's only verdict filter; empty = all articles
        f.verdict = ""
    result = common.find_articles(conn, f, public=True)
    for row in result.rows:
        row["tags"] = common.article_tags(row, f.topic)
    context = {"f": f, "params": f.as_params(), "result": result, "order": common.article_order(f, public=True),
               "sorts": common.ARTICLE_SORTS}
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "results":
        return templates.TemplateResponse(request, "_article_results.html", context)
    options = common.filter_options(conn, f, lambda d: f"Laatste {d} dagen", "Alles")
    options["verdict"] = [("selected", "Geselecteerd")]
    response = page(request, "articles.html", "/artikelen", options=options, **context)
    track_page(request, response, "artikelen")  # the page, not the htmx requests of its filters (above)
    return response


@app.get("/abonneren", response_class=HTMLResponse)
def subscribe(request: Request, nieuwsfeed: str = "", conn: sqlite3.Connection = Depends(get_db)):
    """The feeds to choose from for a subscription request: the pop-up's content (htmx), else a page."""
    context = {"groups": common.by_division(common.topics(conn)), "chosen": nieuwsfeed,
               "subscribe_email": SUBSCRIBE_EMAIL, "site_name": SITE_NAME}
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(request, "_subscribe.html", context)
    return page(request, "subscribe.html", "", **context)


def office_numbers(conn: sqlite3.Connection, days: int = 7) -> dict:
    """The numbers in the funnel on /uitleg: what came in during the last `days` days and how much of it survived.

    - fetched: articles collected; selected: those at least one active topic selected (or were included by hand);
    - summarized: those with a summary; per_topic: selected per active topic, on average;
    - sources: active news sources; topics: active topics.
    """
    since = db.to_iso(datetime.now(timezone.utc) - timedelta(days=days))
    row = conn.execute(
        """
        SELECT COUNT(*) AS fetched,
               COUNT(*) FILTER (WHERE a.status IN ('selected', 'extracted', 'failed')) AS selected,
               COUNT(*) FILTER (WHERE a.summary IS NOT NULL) AS summarized
        FROM articles a WHERE a.fetched_at >= ?
        """,
        (since,),
    ).fetchone()
    topics = conn.execute("SELECT COUNT(*) FROM topics WHERE active = 1").fetchone()[0]
    chosen = conn.execute(
        """
        SELECT COUNT(*) FROM article_topics at
        JOIN articles a ON a.id = at.article_id JOIN topics t ON t.id = at.topic_id
        WHERE t.active = 1 AND a.fetched_at >= ? AND COALESCE(at.override, at.status) IN ('selected', 'include')
        """,
        (since,),
    ).fetchone()[0]
    sources = conn.execute("SELECT COUNT(*) FROM sources WHERE active = 1").fetchone()[0]
    return {**dict(row), "per_topic": round(chosen / topics) if topics else 0, "sources": sources, "topics": topics}


@app.get("/uitleg", response_class=HTMLResponse)
def explanation(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    """How an edition is made, told as a small office (the secretary, the intern, the editor), for readers."""
    response = page(request, "uitleg.html", "/uitleg", numbers=office_numbers(conn), subscribe_email=SUBSCRIBE_EMAIL)
    track_page(request, response, "uitleg")
    return response


# --- old URLs -----------------------------------------------------------------------

@app.get("/digests")
def old_digest_list(topic: str = ""):
    return RedirectResponse(f"/nieuwsfeeds/{topic}" if topic else "/nieuwsfeeds", status_code=301)


@app.get("/digests/{digest_id}")
def old_digest(digest_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT tp.slug FROM digests d JOIN topics tp ON tp.id = d.topic_id WHERE d.id = ? AND d.sent_at IS NOT NULL",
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
