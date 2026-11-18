"""Reader site (Dutch): the sent digests per topic and an overview of the
articles the topics selected, with filters.

Run locally:
    .venv/bin/uvicorn web.reader.app:app --host 127.0.0.1 --port 8000

Read-only by construction: the database is opened with mode=ro and there are no
write routes. It never shows full article text (copyright): only title, source,
date, our summary, topic scores and tags, and a link to the publisher. Draft
digests and rejected articles are not shown.
"""

import sqlite3
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from web import common

HERE = Path(__file__).resolve().parent
templates = common.templates(HERE)
NAV = [("/", "Overzicht"), ("/digests", "Digests"), ("/artikelen", "Artikelen")]

app = FastAPI(title="defense-news", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=common.STATIC_DIR), name="static")
get_db = common.connection(readonly=True)


def page(request: Request, name: str, active: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {
        "site_name": "TNO defensienieuws", "site_tag": None, "nav": NAV, "active": active, "lang": "nl", **context})


def sent_digests(conn, topic_slug: str = "", limit: int = 200, digest_id: int | None = None) -> list[dict]:
    """Sent digests only: a draft may still change or never go out."""
    rows = conn.execute(
        """
        SELECT d.id, d.created_at, d.period_start, d.period_end, d.subject, d.body_md, tp.slug, tp.name AS topic
        FROM digests d JOIN topics tp ON tp.id = d.topic_id
        WHERE d.status = 'sent' AND (? = '' OR tp.slug = ?) AND (? IS NULL OR d.id = ?)
        ORDER BY d.created_at DESC, d.id DESC LIMIT ?
        """,
        (topic_slug, topic_slug, digest_id, digest_id, limit),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["headline"], item["body"] = common.split_digest(r["body_md"])
        result.append(item)
    return result


@app.get("/", response_class=HTMLResponse)
def home(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    latest = []
    for t in common.topics(conn):
        digests = sent_digests(conn, t["slug"], limit=1)
        latest.append({"topic": t, "digest": digests[0] if digests else None})
    recent = common.find_articles(conn, common.ArticleFilter(days=7, min_score=8), public=True)
    return page(request, "home.html", "/", latest=latest, recent=recent.rows[:8])


@app.get("/digests", response_class=HTMLResponse)
def digests(request: Request, topic: str = "", conn: sqlite3.Connection = Depends(get_db)):
    return page(request, "digests.html", "/digests", digests=sent_digests(conn, topic[:100]), topic=topic,
                topics=common.topics(conn))


@app.get("/digests/{digest_id}", response_class=HTMLResponse)
def digest_detail(request: Request, digest_id: int, conn: sqlite3.Connection = Depends(get_db)):
    found = sent_digests(conn, digest_id=digest_id, limit=1)
    if not found:
        raise HTTPException(404, "Digest niet gevonden")
    return page(request, "digest.html", "/digests", d=found[0])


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


@app.exception_handler(404)
def not_found(request: Request, exc):
    response = page(request, "404.html", "", message=getattr(exc, "detail", None) or "Pagina niet gevonden")
    response.status_code = 404
    return response


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
