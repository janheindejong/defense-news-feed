"""Admin site: pipeline status, articles with triage overrides, topic prompts,
feeds, digests and subscribers (tables recipients and subscriptions), and buttons to start jobs.

Run locally:
    .venv/bin/uvicorn web.admin.app:app --host 127.0.0.1 --port 8001

Every page needs a login with the single password ADMIN_PASSWORD from .env
(there is no user name); without it the site answers 503. Logging in sets a
session cookie signed with that password, so changing the password logs
everyone out. Every write is an HTMX request: requests that change something
must carry the HX-Request header, which a page on another site can't add, so
the login cookie can't be abused from elsewhere (CSRF); the cookie is also
SameSite=Strict.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app import costs, db, reach, triage
from web import common
from web.admin import charts, jobs

log = logging.getLogger(__name__)
load_dotenv(db.ROOT / ".env")

HERE = Path(__file__).resolve().parent
templates = common.templates(HERE)
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# The menu. Status (/) is also the site name in the header.
NAV = [("/", "Status"), ("/topics", "Topics"), ("/articles", "Articles"), ("/feeds", "Feeds"),
       ("/telemetry", "Telemetry"), ("/subscribers", "Subscribers")]


def usd(value: float | None) -> str:
    """Dollars for the telemetry: cents for small amounts, "–" when there is nothing to divide by."""
    if value is None:
        return "–"
    return f"${value:.3f}" if 0 < value < 0.1 else f"${value:,.2f}"


templates.env.filters["usd"] = usd
# An edition's ISO week from its period end, as the email and reader number it ("Week 47").
templates.env.filters["week"] = lambda iso: f"Week {common.parse_iso(iso).isocalendar().week}" if iso else ""


# Shown in the header and the browser tab (the reader is "AI Nieuws Analist").
SITE_NAME = "AI Nieuws Analist - Admin"
SESSION_COOKIE = "admin_session"
SESSION_DAYS = 30
PUBLIC_PATHS = ("/login",)


def admin_password() -> str:
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        raise HTTPException(503, "Set ADMIN_PASSWORD in .env to use the admin site.")
    return password


def session_token(password: str) -> str:
    """The login cookie's value: only someone who knew the password can make it."""
    return hmac.new(password.encode(), b"defense-news admin session", hashlib.sha256).hexdigest()


def safe_next(url: str | None) -> str:
    """Where to go after logging in: a path on this site only."""
    return url if url and url.startswith("/") and not url.startswith("//") and "\\" not in url else "/"


def require_admin(request: Request) -> None:
    password = admin_password()
    if request.url.path in PUBLIC_PATHS:
        return
    cookie = request.cookies.get(SESSION_COOKIE, "")
    if secrets.compare_digest(cookie.encode(), session_token(password).encode()):
        return
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    login_url = "/login?" + urlencode({"next": target})
    if request.headers.get("HX-Request") == "true":  # an htmx call after the session ended: reload as the login page
        raise HTTPException(401, "Log in again", headers={"HX-Redirect": login_url})
    raise HTTPException(303, "Log in first", headers={"Location": login_url})


app = FastAPI(title="defense-news admin", dependencies=[Depends(require_admin)], docs_url=None, redoc_url=None,
              openapi_url=None)
app.mount("/static", StaticFiles(directory=common.STATIC_DIR), name="static")
get_db = common.connection(readonly=False)


@app.middleware("http")
async def writes_need_htmx(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and request.headers.get("HX-Request") != "true":
        return PlainTextResponse("Writes must come from the admin pages (HX-Request header missing).", 403)
    return await call_next(request)


def page(request: Request, name: str, active: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {
        "site_name": SITE_NAME, "site_tag": None, "nav": NAV, "active": active, "lang": "en",
        "logout": True, "scripts": ["admin.js"], **context})


# --- login ------------------------------------------------------------------------

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    return templates.TemplateResponse(request, "login.html", {
        "site_name": SITE_NAME, "site_tag": None, "nav": [], "active": None, "lang": "en",
        "next": safe_next(next), "error": None})


@app.post("/login", response_class=HTMLResponse)
async def login(request: Request, password: str = Form(""), next: str = Form("/")):
    if not secrets.compare_digest(password.encode(), admin_password().encode()):
        await asyncio.sleep(1)  # slows down guessing
        return fragment(request, "_login_form.html", next=safe_next(next), error="Wrong password.")
    response = Response(status_code=204, headers={"HX-Redirect": safe_next(next)})
    response.set_cookie(SESSION_COOKIE, session_token(admin_password()), max_age=SESSION_DAYS * 86400,
                        httponly=True, samesite="strict")
    return response


@app.post("/logout")
def logout():
    response = Response(status_code=204, headers={"HX-Redirect": "/login"})
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict")
    return response


def fragment(request: Request, name: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context)


def iso_days_ago(days: int) -> str:
    return db.to_iso(datetime.now(timezone.utc) - timedelta(days=days))


# --- status ----------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def status_page(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    week = iso_days_ago(7)
    runs = [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 15")]
    for r in runs:
        r["stats"] = json.loads(r["stats"]) if r["stats"] else {}
        start, end = common.parse_iso(r["started_at"]), common.parse_iso(r["finished_at"])
        r["duration"] = str(end - start).split(".")[0] if start and end else ""

    topic_rows = []
    for t in common.topics(conn):
        last = conn.execute(
            """
            SELECT d.id, d.status, d.sent_at, d.created_at, d.subject,
                   (SELECT count(*) FROM sends s WHERE s.digest_id = d.id AND s.status = 'sent') AS sent,
                   (SELECT count(*) FROM sends s WHERE s.digest_id = d.id AND s.status = 'failed') AS failed
            FROM digests d WHERE d.topic_id = ? ORDER BY d.id DESC LIMIT 1
            """,
            (t["id"],),
        ).fetchone()
        counts = conn.execute(
            f"""
            SELECT count(*) AS scored, coalesce(sum({common.WANTED}), 0) AS selected
            FROM article_topics t WHERE t.topic_id = ? AND t.scored_at >= ?
            """,
            (t["id"], week),
        ).fetchone()
        subscribers = conn.execute(
            "SELECT count(*) FROM subscriptions s JOIN recipients r ON r.id = s.recipient_id "
            "WHERE s.topic_id = ? AND r.active = 1",
            (t["id"],),
        ).fetchone()[0]
        topic_rows.append({"topic": t, "last": last, "scored": counts["scored"], "selected": counts["selected"],
                           "subscribers": subscribers})

    extraction = conn.execute(
        "SELECT sum(status = 'extracted') AS ok, sum(status = 'failed') AS failed FROM articles WHERE extracted_at >= ?",
        (week,),
    ).fetchone()
    failed_reasons = conn.execute(
        """
        SELECT substr(extract_error, 1, 80) AS error, count(*) AS n FROM articles
        WHERE status = 'failed' AND extracted_at >= ? GROUP BY 1 ORDER BY n DESC LIMIT 5
        """,
        (week,),
    ).fetchall()

    return page(
        request, "status.html", "/",
        runs=runs,
        running=[r for r in runs if r["status"] == "running"],
        statuses=conn.execute("SELECT status, count(*) AS n FROM articles GROUP BY status ORDER BY n DESC").fetchall(),
        topic_rows=topic_rows,
        extraction=extraction,
        failed_reasons=failed_reasons,
        feed_errors=conn.execute(
            "SELECT id, name, last_error, last_fetched_at FROM sources WHERE active = 1 AND last_error IS NOT NULL "
            "ORDER BY name").fetchall(),
        logs=jobs.recent_logs(),
        admin_email=jobs.admin_email(),
    )


@app.post("/actions/{job}", response_class=HTMLResponse)
def start_job(request: Request, job: str, topic: str | None = Form(None), conn: sqlite3.Connection = Depends(get_db)):
    if topic is not None and not any(t["slug"] == topic for t in common.topics(conn)):
        return fragment(request, "_flash.html", ok=False, message=f"Unknown topic {topic}")
    try:
        started = jobs.start(job, topic)
    except jobs.JobError as e:
        return fragment(request, "_flash.html", ok=False, message=str(e))
    return fragment(request, "_flash.html", ok=True, message=f"Started {job}{' for ' + topic if topic else ''}.",
                    log_name=started.name)


@app.get("/logs/{name}", response_class=HTMLResponse)
def view_log(request: Request, name: str):
    try:
        text = jobs.read_log(name)
    except FileNotFoundError:
        raise HTTPException(404)
    return page(request, "log.html", "/", name=name, text=text)


# --- articles -------------------------------------------------------------------

ARTICLE_STATUSES = ["new", "selected", "rejected", "extracted", "failed"]
VERDICTS = [("selected", "Selected"), ("rejected", "Rejected"), ("include", "Included by hand"),
            ("exclude", "Excluded by hand"), ("unscored", "Not scored")]


@app.get("/articles", response_class=HTMLResponse)
def articles(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    f = common.ArticleFilter.from_query(request.query_params)
    result = None
    if common.article_order(f)[0] in ("clicks", "likes"):  # sorted in the database, with telemetry.db attached
        result = reader_numbers(conn, lambda: common.find_articles(conn, f, public=False), None)
        if result is None:  # no telemetry.db: newest first
            f.sort, f.dir = "", ""
    result = result or common.find_articles(conn, f, public=False)
    numbers = reader_numbers(conn, lambda: reach.per_article(conn), {})
    for row in result.rows:
        row["readers"] = numbers.get(row["id"], NO_READERS)
    context = {"f": f, "params": f.as_params(), "result": result, "order": common.article_order(f),
               "sorts": common.ARTICLE_SORTS}
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "results":
        return fragment(request, "_article_results.html", **context)
    options = common.filter_options(conn, f, lambda d: f"Last {d} days", "All time")
    options |= {"status": [(s, s) for s in ARTICLE_STATUSES], "verdict": VERDICTS}
    return page(request, "articles.html", "/articles", options=options, **context)


def article_or_404(conn, article_id: int) -> dict:
    row = conn.execute(
        "SELECT a.*, s.name AS source FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.id = ?",
        (article_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such article")
    article = dict(row)
    common.attach_verdicts(conn, [article], public=False)
    return article


@app.get("/articles/{article_id}", response_class=HTMLResponse)
def article_detail(request: Request, article_id: int, conn: sqlite3.Connection = Depends(get_db)):
    article = article_or_404(conn, article_id)
    scored = {v["topic_id"] for v in article["topics"]}
    return page(
        request, "article.html", "/articles", a=article, score_window=triage.SCORE_WINDOW_DAYS,
        unscored=[t for t in common.topics(conn) if t["id"] not in scored],
        digests=conn.execute(
            """
            SELECT d.id, d.subject, d.status, d.sent_at, tp.name AS topic FROM digest_articles da
            JOIN digests d ON d.id = da.digest_id JOIN topics tp ON tp.id = d.topic_id
            WHERE da.article_id = ? ORDER BY d.id DESC
            """,
            (article_id,),
        ).fetchall(),
    )


@app.post("/articles/{article_id}/override", response_class=HTMLResponse)
def set_override(request: Request, article_id: int, topic_id: int = Form(...), value: str = Form(...),
                 conn: sqlite3.Connection = Depends(get_db)):
    if value not in ("include", "exclude", "clear"):
        raise HTTPException(400, "value must be include, exclude or clear")
    with conn:
        changed = conn.execute(
            "UPDATE article_topics SET override = ? WHERE article_id = ? AND topic_id = ?",
            (None if value == "clear" else value, article_id, topic_id),
        ).rowcount
    if not changed:
        raise HTTPException(404, "This topic hasn't scored the article")
    # An included article that no topic wanted yet must still be downloaded.
    triage.update_article_status(conn)
    article = article_or_404(conn, article_id)
    verdict = next(v for v in article["topics"] if v["topic_id"] == topic_id)
    return fragment(request, "_verdict.html", a=article, v=verdict)


# --- topics and feeds ----------------------------------------------------------------

@app.get("/topics", response_class=HTMLResponse)
def topic_list(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    """Every topic with its readers, all time and in the last 7 days."""
    week = iso_days_ago(7)
    empty = {"views": 0, "clicks": 0, "readers": 0}
    periods = reader_numbers(conn, lambda: [
        (reach.per_topic(conn, since), reach.likes_per_topic(conn, since), reach.totals(conn, since))
        for since in (None, week)], [({}, {}, empty)] * 2)

    def numbers(seen: dict, likes: dict) -> dict:
        return {"readers": seen.get("readers", 0), "views": seen.get("views", 0), "clicks": seen.get("clicks", 0),
                "likes": likes}

    topic_list = common.topics(conn, include_inactive=True)
    rows = [{**dict(t), "periods": [numbers(seen.get(t["id"], {}), likes.get(t["id"], 0)) for seen, likes, _ in periods]}
            for t in topic_list]
    # Readers are counted over all topics at once (one person reading two topics is one reader); likes add up.
    totals = [numbers(total, sum(likes.values())) for _, likes, total in periods]
    return page(request, "topics.html", "/topics", groups=common.by_division(rows), totals=totals)


@app.get("/topics/{slug}", response_class=HTMLResponse)
def topic_detail(request: Request, slug: str, days: int = 28, conn: sqlite3.Connection = Depends(get_db)):
    """A topic's reach and cost, and its digests. Its prompts and config are in config/, not here."""
    row = conn.execute("SELECT * FROM topics WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such topic")
    return page(request, "topic.html", "/topics", topic=row, periods=TELEMETRY_PERIODS,
                telemetry=topic_telemetry(conn, row["id"], days if days in TELEMETRY_PERIODS else 28))


# The Feeds page's periods (days; 0 = all time) and the columns it sorts on.
FEED_PERIODS = {28: "4 weeks", 84: "12 weeks", 0: "All"}
FEED_SORTS = ("fetched", "selected", "extracted", "in_edition", "yield", "clicks", "likes", "fail_rate", "name")
# A feed whose downloads fail this often (over at least FAIL_MIN_TRIED tries) is flagged.
FAIL_WARN = 0.15
FAIL_MIN_TRIED = 5


def feed_funnel(conn: sqlite3.Connection, since: str | None) -> list[dict]:
    """Per RSS feed, what became of the articles fetched since `since` (None = all time).

    fetched → selected (by at least one topic, at the first look or by hand) →
    extracted (full text downloaded; failed = it wasn't) → in an edition (a sent one).
    yield = in an edition / fetched; fail_rate = failed / (extracted + failed).
    """
    rows = conn.execute(
        """
        SELECT s.id, s.name, s.url, s.active, s.last_fetched_at, s.last_error, tp.slug AS topic,
               count(a.id) AS fetched,
               count(CASE WHEN a.status IN ('selected', 'extracted', 'failed') THEN 1 END) AS selected,
               count(CASE WHEN a.status = 'extracted' THEN 1 END) AS extracted,
               count(CASE WHEN a.status = 'failed' THEN 1 END) AS failed,
               count(CASE WHEN EXISTS (
                   SELECT 1 FROM digest_articles da JOIN digests d ON d.id = da.digest_id
                   WHERE da.article_id = a.id
                     AND d.sent_at IS NOT NULL
               ) THEN 1 END) AS in_edition
        FROM sources s
        LEFT JOIN topics tp ON tp.id = s.topic_id
        LEFT JOIN articles a ON a.source_id = s.id AND (:since IS NULL OR a.fetched_at >= :since)
        GROUP BY s.id
        """,
        {"since": since},
    ).fetchall()
    feeds = []
    for row in rows:
        feed = dict(row)
        tried = feed["extracted"] + feed["failed"]
        feed["yield"] = feed["in_edition"] / feed["fetched"] if feed["fetched"] else None
        feed["fail_rate"] = feed["failed"] / tried if tried else None
        feed["fail_warn"] = tried >= FAIL_MIN_TRIED and feed["fail_rate"] >= FAIL_WARN
        feeds.append(feed)
    return feeds


def add_feed_readers(conn: sqlite3.Connection, feeds: list[dict], since: str | None) -> None:
    """Add the clicks and likes on each feed's articles fetched in the period."""
    numbers = reader_numbers(conn, lambda: reach.per_article(conn), {})
    totals: dict[int, dict] = {}
    if numbers:
        marks = ",".join("?" * len(numbers))
        for row in conn.execute(f"SELECT id, source_id FROM articles WHERE id IN ({marks}) "
                                "AND (? IS NULL OR fetched_at >= ?)", (*numbers, since, since)):
            total = totals.setdefault(row["source_id"], {"clicks": 0, "likes": 0})
            total["clicks"] += numbers[row["id"]]["clicks"]
            total["likes"] += numbers[row["id"]]["likes"]
    for feed in feeds:
        feed.update(totals.get(feed["id"], {"clicks": 0, "likes": 0}))


def sort_feeds(feeds: list[dict], sort: str) -> list[dict]:
    """Active feeds first; then by name (A–Z) or by the chosen number (highest first, unknown last)."""
    if sort == "name":
        return sorted(feeds, key=lambda f: (not f["active"], f["name"].casefold()))
    return sorted(feeds, key=lambda f: (not f["active"], f[sort] is None, -(f[sort] or 0), f["name"].casefold()))


@app.get("/feeds", response_class=HTMLResponse)
def feeds(request: Request, days: int = 28, sort: str = "in_edition", conn: sqlite3.Connection = Depends(get_db)):
    days = days if days in FEED_PERIODS else 28
    sort = sort if sort in FEED_SORTS else "in_edition"
    since = iso_days_ago(days) if days else None
    feeds_found = feed_funnel(conn, since)
    add_feed_readers(conn, feeds_found, since)
    rows = sort_feeds(feeds_found, sort)
    return page(request, "feeds.html", "/feeds", feeds=rows, days=days, sort=sort, periods=FEED_PERIODS)


# --- digests --------------------------------------------------------------------------

def digest_or_404(conn, digest_id: int):
    row = conn.execute(
        "SELECT d.*, tp.name AS topic, tp.slug FROM digests d JOIN topics tp ON tp.id = d.topic_id WHERE d.id = ?",
        (digest_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such digest")
    return row


@app.get("/digests/{digest_id}", response_class=HTMLResponse)
def digest_detail(request: Request, digest_id: int, conn: sqlite3.Connection = Depends(get_db)):
    d = digest_or_404(conn, digest_id)
    used = conn.execute(
        """
        SELECT a.id, a.title, s.name AS source, t.score FROM digest_articles da
        JOIN articles a ON a.id = da.article_id JOIN sources s ON s.id = a.source_id
        LEFT JOIN article_topics t ON t.article_id = a.id AND t.topic_id = ?
        WHERE da.digest_id = ? ORDER BY da.position
        """,
        (d["topic_id"], digest_id),
    ).fetchall()
    sends = conn.execute(
        "SELECT r.email, s.status, s.sent_at, s.error FROM sends s JOIN recipients r ON r.id = s.recipient_id "
        "WHERE s.digest_id = ? ORDER BY r.email",
        (digest_id,),
    ).fetchall()
    chief = json.loads(d["chief_notes"]) if d["chief_notes"] else None
    return page(request, "digest.html", "/topics", d=d, used=used, sends=sends, chief=chief)


@app.get("/digests/{digest_id}/email", response_class=HTMLResponse)
def digest_email(digest_id: int, conn: sqlite3.Connection = Depends(get_db)):
    # Shown in a sandboxed iframe on the digest page: the email exactly as sent.
    return HTMLResponse(digest_or_404(conn, digest_id)["body_html"],
                        headers={"Content-Security-Policy": "script-src 'none'"})


# --- telemetry ------------------------------------------------------------------------

TELEMETRY_PERIODS = {28: "4 weeks", 84: "12 weeks", 0: "All"}
TELEMETRY_FEEDS = 15  # the Per feed table shows the feeds with the most clicks; the rest on the Feeds page
TOPIC_LINES = 4  # the Per topic chart draws the topics with the most visitors, and the others as one line


def per(amount: float, count: float) -> float | None:
    return amount / count if count else None


NO_READERS = {"clicks": 0, "likes": 0}


def reader_numbers(conn: sqlite3.Connection, read, default):
    """read() with telemetry.db attached, or default when there is no usable telemetry.db."""
    return with_reach(conn, read)[0] or default


def with_reach(conn: sqlite3.Connection, read):
    """read() with telemetry.db attached; (result, None), or (None, why not) without a usable telemetry.db."""
    if not db.telemetry_available(common.db_path()):
        return None, "data/telemetry.db doesn't exist yet."
    try:
        db.attach_telemetry(conn, common.db_path())
    except db.SchemaError as e:
        return None, str(e)
    try:
        return read(), None
    finally:
        conn.execute("DETACH DATABASE telemetry")


def subscriber_counts(conn: sqlite3.Connection) -> tuple[dict[int, int], int]:
    """({topic_id: active subscribers}, active subscribers of any topic)."""
    rows = conn.execute("SELECT s.topic_id, count(*) AS n FROM subscriptions s JOIN recipients r ON r.id = s.recipient_id "
                        "WHERE r.active = 1 GROUP BY s.topic_id")
    total = conn.execute("SELECT count(DISTINCT r.id) FROM recipients r JOIN subscriptions s ON s.recipient_id = r.id "
                         "WHERE r.active = 1").fetchone()[0]
    return {r["topic_id"]: r["n"] for r in rows}, total


def editions_sent(conn: sqlite3.Connection, since: str | None) -> dict[int, int]:
    """{topic_id: editions written in the period that reached someone}."""
    rows = conn.execute(
        """
        SELECT topic_id, count(*) AS n FROM digests d
        WHERE (:since IS NULL OR d.created_at >= :since)
          AND d.sent_at IS NOT NULL
        GROUP BY topic_id
        """,
        {"since": since},
    )
    return {r["topic_id"]: r["n"] for r in rows}


def period_weeks(conn: sqlite3.Connection, days: int) -> float:
    """The period's length in weeks; "All" runs from the first filed call (at least one week)."""
    if days:
        return days / 7
    first = common.parse_iso(conn.execute("SELECT min(called_at) FROM llm_calls").fetchone()[0])
    return max((datetime.now(timezone.utc) - first).days / 7, 1) if first else 1


def topic_telemetry(conn: sqlite3.Connection, topic_id: int, days: int) -> dict:
    """The topic page: the period's reach and cost, the cost per role, and every digest (drafts too)."""
    since = iso_days_ago(days) if days else None
    prices = costs.load_prices()
    the_bill = costs.bill(conn, since or "", db.to_iso(datetime.now(timezone.utc) + timedelta(seconds=1)), prices)
    cost = the_bill.topic(topic_id)
    subscribers = subscriber_counts(conn)[0].get(topic_id, 0)
    edition_costs = {e["id"]: e["cost"] for e in costs.sent_editions(conn, topic_id, prices)}
    reached, reach_missing = with_reach(conn, lambda: (
        reach.per_topic(conn, since).get(topic_id, {}), reach.per_edition(conn, topic_id),
        reach.likes_per_edition(conn, topic_id), reach.per_week(conn, since, [topic_id])))
    seen, per_edition, likes, weeks = reached or ({}, {}, {}, {})
    digests = [{**dict(d), **per_edition.get(d["id"], {"views": 0, "clicks": 0, "readers": 0}),
                "likes": likes.get(d["id"], 0),
                "cost": edition_costs.get(d["id"])} for d in topic_digests(conn, topic_id)]
    views, clicks, readers = seen.get("views", 0), seen.get("clicks", 0), seen.get("readers", 0)
    roles = costs.by_role(the_bill.costs.get(topic_id, {}))
    return {"days": days, "cost": cost, "editions_sent": editions_sent(conn, since).get(topic_id, 0),
            "subscribers": subscribers, "per_subscriber_week": per(cost, subscribers * period_weeks(conn, days)),
            "views": views, "per_view": per(cost, views), "clicks": clicks, "per_click": per(cost, clicks),
            "readers": readers, "per_reader": per(cost, readers),
            "chart": charts.week_chart(weeks, [("views", "Views"), ("clicks", "Clicks"), ("readers", "Unique visitors")]),
            "roles": [(role, amount, 100 * amount / cost if cost else 0) for role, amount in roles.items()],
            "digests": digests, "reach_missing": reach_missing}


def topic_digests(conn: sqlite3.Connection, topic_id: int) -> list[sqlite3.Row]:
    """A topic's digests, newest first, with their number of articles and of sends."""
    return conn.execute(
        """
        SELECT d.id, d.created_at, d.period_end, d.status, d.sent_at, d.subject, d.model_used,
               (SELECT count(*) FROM digest_articles da WHERE da.digest_id = d.id) AS articles,
               (SELECT count(*) FROM sends s WHERE s.digest_id = d.id AND s.status = 'sent') AS sent,
               (SELECT count(*) FROM sends s WHERE s.digest_id = d.id AND s.status = 'failed') AS failed
        FROM digests d WHERE d.topic_id = ? ORDER BY d.created_at DESC, d.id DESC
        """,
        (topic_id,),
    ).fetchall()


@app.get("/telemetry", response_class=HTMLResponse)
def telemetry(request: Request, days: int = 28, conn: sqlite3.Connection = Depends(get_db)):
    """What the office costs (app.costs) against what readers do with it (app.reach), per topic."""
    days = days if days in TELEMETRY_PERIODS else 28
    since = iso_days_ago(days) if days else None
    prices = costs.load_prices()
    the_bill = costs.bill(conn, since or "", db.to_iso(datetime.now(timezone.utc) + timedelta(seconds=1)), prices)
    weeks = period_weeks(conn, days)
    subscribers, all_subscribers = subscriber_counts(conn)
    editions = editions_sent(conn, since)
    reached, reach_missing = with_reach(conn, lambda: (
        reach.per_topic(conn, since), reach.totals(conn, since)))
    topic_reach, total_reach = reached or ({}, {"views": 0, "clicks": 0, "readers": 0, "automated_visitors": 0})

    rows = []
    for t in common.topics(conn, include_inactive=True):
        cost, seen = the_bill.topic(t["id"]), topic_reach.get(t["id"], {})
        if not (cost or editions.get(t["id"]) or seen or (t["active"] and subscribers.get(t["id"]))):
            continue
        views, clicks, subs = seen.get("views", 0), seen.get("clicks", 0), subscribers.get(t["id"], 0)
        rows.append({"topic": t, "cost": cost, "editions": editions.get(t["id"], 0),
                     "per_edition": per(cost, editions.get(t["id"], 0)), "subscribers": subs,
                     "per_subscriber_week": per(cost, subs * weeks), "views": views, "per_view": per(cost, views),
                     "clicks": clicks, "per_click": per(cost, clicks), "readers": seen.get("readers", 0),
                     "per_reader": per(cost, seen.get("readers", 0))})
    rows.sort(key=lambda r: -r["cost"])
    lines = topic_lines(rows)

    total = the_bill.total
    summary = {"cost": total, "per_week": total / weeks, "editions": sum(editions.values()),
               "per_edition": per(total, sum(editions.values())), "subscribers": all_subscribers,
               "per_subscriber_week": per(total, all_subscribers * weeks), **total_reach,
               "per_view": per(total, total_reach["views"]), "per_click": per(total, total_reach["clicks"]),
               "per_reader": per(total, total_reach["readers"])}
    feeds = feed_funnel(conn, since)
    add_feed_readers(conn, feeds, since)
    feeds = [{**f, "per_article": per(f["clicks"], f["in_edition"])} for f in feeds if f["fetched"] or f["clicks"]]
    feeds.sort(key=lambda f: (-f["clicks"], -f["likes"], -f["in_edition"], f["name"].casefold()))
    return page(request, "telemetry.html", "/telemetry", days=days, periods=TELEMETRY_PERIODS, rows=rows,
                feeds=feeds[:TELEMETRY_FEEDS], more_feeds=max(len(feeds) - TELEMETRY_FEEDS, 0),
                summary=summary, unassigned=the_bill.topic(None), unpriced=the_bill.unpriced_calls,
                calls=the_bill.calls, reach_missing=reach_missing,
                roles=office_role_costs(conn, prices), cost_chart=charts.week_chart(
                    costs.per_week_by_role(conn, since, prices),
                    [("intern", "Intern"), ("editor", "Editor"), ("chief", "Editor-in-chief")],
                    stacked=True, money=True),
                traffic_chart=reader_numbers(conn, lambda: charts.week_chart(
                    reach.traffic_per_week(conn, since), [("visitors", "Unique visitors"), ("page_views", "Page views"),
                                                          ("views", "Digest views"), ("clicks", "Clicks")]), None),
                pages=reader_pages(conn),
                topic_readers_chart=reader_numbers(conn, lambda: readers_per_topic_week(conn, since, lines), None),
                topic_cost_chart=cost_per_topic_week(conn, since, lines, prices))


def office_role_costs(conn: sqlite3.Connection, prices) -> dict[str, dict[str, float]]:
    """{"all": {"intern", "editor", "chief"}, "week": the same for the last 7 days}, whatever the page's period."""
    end = db.to_iso(datetime.now(timezone.utc) + timedelta(seconds=1))
    return {"all": costs.bill(conn, "", end, prices).office_roles(),
            "week": costs.bill(conn, iso_days_ago(7), end, prices).office_roles()}


# How the Pages section names the reader's pages (app.events.PAGES), and where they are.
READER_PAGES = {"nieuwsbrieven": ("Nieuwsbrieven", "/nieuwsfeeds"), "artikelen": ("Artikelen", "/artikelen"),
                "uitleg": ("Uitleg", "/uitleg")}


def reader_pages(conn: sqlite3.Connection) -> list[dict]:
    """Views and visitors of the reader's own pages, all time and in the last 7 days, whatever the page's period."""
    numbers = reader_numbers(conn, lambda: (reach.page_views(conn, None), reach.page_views(conn, iso_days_ago(7))),
                             None)
    if numbers is None:
        return []
    total, week = numbers
    return [{"name": READER_PAGES[p][0], "path": READER_PAGES[p][1], "all": total[p], "week": week[p]}
            for p in total]


def topic_lines(rows: list[dict]) -> list[tuple[str, str, list[int]]]:
    """The Per topic charts' lines, [(key, label, topic ids)]: the TOPIC_LINES topics with the most unique
    visitors (then cost), each on its own, and the other topics of the table as one line.

    Both charts draw the same lines in the same order, so a topic has the same colour in each.
    """
    ranked = sorted((r for r in rows if r["readers"] or r["cost"]),
                    key=lambda r: (-r["readers"], -r["cost"], r["topic"]["name"].casefold()))
    top, others = ranked[:TOPIC_LINES], ranked[TOPIC_LINES:]
    lines = [(str(r["topic"]["id"]), r["topic"]["name"], [r["topic"]["id"]]) for r in top]
    if others:
        lines.append(("other", f"{len(others)} other" + ("s" if len(others) > 1 else ""),
                      [r["topic"]["id"] for r in others]))
    return lines


def readers_per_topic_week(conn: sqlite3.Connection, since: str | None, lines) -> dict | None:
    """A chart of the unique visitors per week of each line. Needs telemetry.db attached.

    A line of several topics counts a visitor of more than one of them once.
    """
    by_week: dict[str, dict] = {}
    for key, _, ids in lines:
        for week, counts in reach.per_week(conn, since, ids).items():
            by_week.setdefault(week, {})[key] = counts["readers"]
    return charts.week_chart(by_week, [(key, label) for key, label, _ in lines])


def cost_per_topic_week(conn: sqlite3.Connection, since: str | None, lines, prices) -> dict | None:
    """A chart of each line's cost per week (app.costs.bill per week, so summaries are shared out as everywhere).

    Summaries no topic selected are in no line.
    """
    by_week: dict[str, dict] = {}
    for week in costs.per_week_by_role(conn, since, prices):
        start = max(f"{week}T00:00:00Z", since or "")
        end = (date.fromisoformat(week) + timedelta(weeks=1)).isoformat() + "T00:00:00Z"
        week_bill = costs.bill(conn, start, end, prices)
        by_week[week] = {key: sum(week_bill.topic(i) for i in ids) for key, _, ids in lines}
    return charts.week_chart(by_week, [(key, label) for key, label, _ in lines], money=True)


# --- subscribers (table recipients) -----------------------------------------------------------------------

def subscribers_context(conn) -> dict:
    topic_list = common.topics(conn)
    subscribed = {(r["recipient_id"], r["topic_id"]) for r in conn.execute("SELECT * FROM subscriptions")}
    rows = conn.execute(
        """
        SELECT r.*, (SELECT max(sent_at) FROM sends s WHERE s.recipient_id = r.id AND s.status = 'sent') AS last_sent
        FROM recipients r ORDER BY r.active DESC, r.email
        """
    ).fetchall()
    return {"subscribers": rows, "topics": topic_list, "subscribed": subscribed}


@app.get("/subscribers", response_class=HTMLResponse)
def subscribers(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    return page(request, "subscribers.html", "/subscribers", **subscribers_context(conn))


@app.post("/subscribers", response_class=HTMLResponse)
async def add_subscriber(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    form = await request.form()
    email = str(form.get("email") or "").strip()
    name = str(form.get("name") or "").strip() or None
    topic_ids = {int(t) for t in form.getlist("topic") if str(t).isdigit()}
    message, ok = None, True

    if not EMAIL.match(email):
        message, ok = f"Not a valid email address: {email!r}", False
    else:
        try:
            with conn:
                recipient_id = conn.execute("INSERT INTO recipients (email, name) VALUES (?, ?)",
                                            (email, name)).lastrowid
                conn.executemany(
                    "INSERT INTO subscriptions (recipient_id, topic_id) SELECT ?, id FROM topics WHERE id = ?",
                    [(recipient_id, t) for t in topic_ids],
                )
            message = f"Added {email}."
        except sqlite3.IntegrityError:
            message, ok = f"{email} is already on the list.", False

    return fragment(request, "_subscribers.html", message=message, ok=ok, **subscribers_context(conn))


@app.post("/subscribers/{recipient_id}", response_class=HTMLResponse)
def update_subscriber(request: Request, recipient_id: int, field: str = Form(...), value: str = Form(""),
                     conn: sqlite3.Connection = Depends(get_db)):
    with conn:
        if field == "active":
            changed = conn.execute("UPDATE recipients SET active = ? WHERE id = ?",
                                   (1 if value == "1" else 0, recipient_id)).rowcount
        elif field == "name":
            changed = conn.execute("UPDATE recipients SET name = ? WHERE id = ?",
                                   (value.strip() or None, recipient_id)).rowcount
        elif field.startswith("topic-") and field[6:].isdigit():
            topic_id = int(field[6:])
            if value == "1":
                conn.execute("INSERT OR IGNORE INTO subscriptions (recipient_id, topic_id) "
                             "SELECT r.id, t.id FROM recipients r, topics t WHERE r.id = ? AND t.id = ?",
                             (recipient_id, topic_id))
            else:
                conn.execute("DELETE FROM subscriptions WHERE recipient_id = ? AND topic_id = ?",
                             (recipient_id, topic_id))
            changed = 1
        else:
            raise HTTPException(400, "Unknown field")
    if not changed:
        raise HTTPException(404, "No such subscriber")
    return fragment(request, "_subscribers.html", message=None, ok=True, **subscribers_context(conn))


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
