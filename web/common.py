"""Code shared by the reader site (web/reader) and the admin site (web/admin).

Both sites only read and write the SQLite database; they never call the AI and
never send email themselves. The reader opens the database read-only.

DEFENSE_NEWS_DB overrides the database path, e.g. to click through a copy:
    DEFENSE_NEWS_DB=/path/to/copy.db .venv/bin/uvicorn web.admin.app:app --port 8001
"""

import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import markdown
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, FileSystemLoader
from markupsafe import Markup, escape

from app import db, llm, reach, stats, triage
from app.digest import DUTCH_MONTHS
from app.topics import configured_topic

WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"
LOCAL_TZ = ZoneInfo("Europe/Amsterdam")
PAGE_SIZE = 50
PERIODS = (7, 30, 90, 365)

# An article counts as chosen for a topic when the topic selected it or it was
# included by hand, and it wasn't excluded by hand.
WANTED = stats.WANTED


def db_path() -> Path:
    return Path(os.environ.get("DEFENSE_NEWS_DB") or db.DB_PATH)


def connection(readonly: bool):
    """FastAPI dependency: one connection per request."""
    def dependency():
        conn = db.connect(db_path(), readonly=readonly)
        try:
            yield conn
        finally:
            conn.close()
    return dependency


def templates(app_dir: Path) -> Jinja2Templates:
    env_templates = Jinja2Templates(directory=str(app_dir / "templates"))
    env = env_templates.env
    env.loader = ChoiceLoader([FileSystemLoader(str(app_dir / "templates")),
                               FileSystemLoader(str(WEB_DIR / "templates"))])
    env.filters.update(local_time=local_time, date_nl=date_nl, date_en=date_en, md=render_markdown, number_nl=number_nl,
                       from_json=lambda v: json.loads(v) if v else [], highlight=highlight)
    env.globals["query_string"] = query_string
    env.globals["asset_version"] = asset_version
    return env_templates


# --- formatting -------------------------------------------------------------

def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def local_time(value: str | None) -> str:
    """'2026-11-18T15:15:00Z' → '2026-11-18 16:15' (Amsterdam)."""
    dt = parse_iso(value)
    return dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M") if dt else ""


def date_nl(value: str | None) -> str:
    """'2026-11-18T15:15:00Z' → '18 nov 2026'."""
    dt = parse_iso(value)
    if not dt:
        return ""
    dt = dt.astimezone(LOCAL_TZ)
    return f"{dt.day} {DUTCH_MONTHS[dt.month - 1]} {dt.year}"


def date_en(value: str | None) -> str:
    dt = parse_iso(value)
    return dt.astimezone(LOCAL_TZ).strftime("%d %b %Y") if dt else ""


def asset_version(path: str) -> int:
    """Version for a static file's URL (?v=...): its modification time. A changed
    file gets a new URL, so browsers don't keep using a cached old copy."""
    try:
        return int((STATIC_DIR / path).stat().st_mtime)
    except OSError:
        return 0


number_nl = stats.number_nl


def render_markdown(text: str | None) -> Markup:
    """Digest Markdown as HTML for the sites (the email lays out the same Markdown itself, app.mailer.email_body).

    Only used for digests: their text is validated by app.digest.validate, the
    same trust level as the emails themselves. Never use it for feed content.
    """
    if not text:
        return Markup("")
    return Markup(markdown.markdown(text, extensions=["extra", "sane_lists"]))


def highlight(text: str | None, query: str = "") -> Markup:
    """Text, escaped, with each case-insensitive occurrence of query in <mark>."""
    if not text:
        return Markup("")
    if not query:
        return escape(text)
    parts, pos = [], 0
    for m in re.finditer(re.escape(query), text, re.IGNORECASE):
        parts += [escape(text[pos:m.start()]), Markup("<mark>%s</mark>") % m.group()]
        pos = m.end()
    parts.append(escape(text[pos:]))
    return Markup("").join(parts)


def split_digest(body_md: str) -> tuple[str, str]:
    """digests.body_md starts with '# Headline'; return (headline, rest)."""
    first, _, rest = body_md.partition("\n")
    if first.startswith("# "):
        return first[2:].strip(), rest.strip()
    return "", body_md


def query_string(params: dict, **changes) -> str:
    """Current filters with some values changed, as a URL query string."""
    out = {}
    for key, value in (params | changes).items():
        if key == "days":
            out[key] = value or "all"  # 0 is 'all time', not the default
        elif key == "page":
            if value and value > 1:
                out[key] = value
        elif value not in (None, "", 0):
            out[key] = value
    return urlencode(out)


# --- topics -------------------------------------------------------------------

def topics(conn: sqlite3.Connection, include_inactive: bool = False) -> list[sqlite3.Row]:
    """Topics grouped per division (in the order of divisions.md), topics for all of DSS last.

    division / division_name are NULL for a topic for all of DSS.
    """
    where = "" if include_inactive else "WHERE t.active = 1"
    return conn.execute(
        f"""
        SELECT t.id, t.slug, t.name, t.subject, t.active, t.division, d.name AS division_name
        FROM topics t LEFT JOIN divisions d ON d.slug = t.division {where}
        ORDER BY d.position IS NULL, d.position, t.id
        """
    ).fetchall()


def by_division(items: list, topic=lambda item: item) -> list[dict]:
    """Split items (in common.topics order) into groups per division: [{"name", "items"}].

    topic: how to get the topic row of an item. The name of a group for all of DSS is None.
    """
    groups: list[dict] = []
    for item in items:
        row = topic(item)
        if not groups or groups[-1]["division"] != row["division"]:
            groups.append({"division": row["division"], "name": row["division_name"], "items": []})
        groups[-1]["items"].append(item)
    return groups


def topic_tags(slug: str) -> list[str]:
    """The tag list of the topic's triage prompt, as sent (empty if it can't be rendered)."""
    try:
        return triage.TAG_LINE.findall(configured_topic(slug).render("triage", today=""))
    except (OSError, ValueError):
        return []


# --- article overview -----------------------------------------------------------

@dataclass
class ArticleFilter:
    """Filters from the query string. Empty values mean 'no filter'."""
    topic: str = ""       # topic slug
    tag: str = ""
    source: int = 0       # source id
    days: int = 30        # 0 = all time
    min_score: int = 0
    q: str = ""           # search in title and summary (or, without one, the feed's snippet)
    status: str = ""      # admin only: articles.status
    verdict: str = ""     # admin: selected / rejected / include / exclude / unscored; the reader: only "selected"
    sort: str = ""        # a key of ARTICLE_SORTS (the reader: of READER_SORTS); empty = newest first
    dir: str = ""         # asc / desc; empty = the sort's own direction
    page: int = 1

    @classmethod
    def from_query(cls, params) -> "ArticleFilter":
        values = {}
        for f in fields(cls):
            raw = (params.get(f.name) or "").strip()
            if not raw:
                continue
            if f.name == "days" and raw == "all":
                values["days"] = 0
            elif f.type in (int, "int"):
                try:
                    values[f.name] = max(0, int(raw))
                except ValueError:
                    continue
            else:
                values[f.name] = raw[:200]
        result = cls(**values)
        result.page = max(1, result.page)
        result.min_score = min(10, result.min_score)
        return result

    def as_params(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}


# The article lists sort on these columns, over all matching articles: (SQL, first direction).
# "score" is the highest score among the verdicts that match the filters (built in find_articles).
# Clicks and likes are in telemetry.db, which must be attached for them (app.db.attach_telemetry).
ARTICLE_SORTS = {
    "date": ("COALESCE(a.published_at, a.fetched_at)", "desc"),
    "title": ("a.title COLLATE NOCASE", "asc"),
    "source": ("s.name COLLATE NOCASE", "asc"),
    "score": (None, "desc"),
    "status": ("a.status", "asc"),
    "clicks": (reach.ARTICLE_CLICKS, "desc"),
    "likes": (reach.ARTICLE_LIKES, "desc"),
}
# The reader's columns: no status, and readers' clicks and likes stay in the admin.
READER_SORTS = ("date", "title", "source", "score")


def article_order(f: "ArticleFilter", public: bool = False) -> tuple[str, str]:
    """The sort key and direction the list is in: the filter's, or newest first."""
    allowed = READER_SORTS if public else ARTICLE_SORTS
    key = f.sort if f.sort in allowed else "date"
    direction = f.dir if f.dir in ("asc", "desc") and key == f.sort else ARTICLE_SORTS[key][1]
    return key, direction


@dataclass
class ArticlePage:
    rows: list[dict]
    total: int
    page: int
    pages: int


def find_articles(conn: sqlite3.Connection, f: ArticleFilter, public: bool) -> ArticlePage:
    """Articles matching the filter in article_order's order (newest first by default), with their per-topic verdicts.

    public=True (reader site): every article that an active topic scored, chosen or
    not (verdict "selected": only those an active topic chose); topic, tag and
    score filters apply to the active topics' verdicts. Never full_text.
    """
    where, args = [], []

    if f.days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=f.days)
        where.append("COALESCE(a.published_at, a.fetched_at) >= ?")
        args.append(db.to_iso(cutoff))
    if f.source:
        where.append("a.source_id = ?")
        args.append(f.source)
    if f.q:
        where.append("(a.title LIKE ? ESCAPE '\\' OR COALESCE(a.summary, a.rss_summary) LIKE ? ESCAPE '\\')")
        pattern = "%" + f.q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [pattern, pattern]
    if f.status and not public:
        where.append("a.status = ?")
        args.append(f.status)

    # Conditions on the topic verdict, combined in one EXISTS so that topic,
    # tag and score all refer to the same verdict.
    verdict, verdict_args = ["tp.active = 1"] if public else [], []
    if public and f.verdict == "selected":
        verdict.append(WANTED)
    if f.topic:
        verdict.append("tp.slug = ?")
        verdict_args.append(f.topic)
    if f.min_score:
        verdict.append("t.score >= ?")
        verdict_args.append(f.min_score)
    if f.tag:
        verdict.append("EXISTS (SELECT 1 FROM json_each(t.tags) WHERE json_each.value = ?)")
        verdict_args.append(f.tag)
    if not public and f.verdict in ("selected", "rejected"):
        verdict.append("t.status = ?")
        verdict_args.append(f.verdict)
    if not public and f.verdict in ("include", "exclude"):
        verdict.append("t.override = ?")
        verdict_args.append(f.verdict)

    if not public and f.verdict == "unscored":
        if f.topic:
            where.append("NOT EXISTS (SELECT 1 FROM article_topics t JOIN topics tp ON tp.id = t.topic_id "
                         "WHERE t.article_id = a.id AND tp.slug = ?)")
            args.append(f.topic)
        else:
            where.append("NOT EXISTS (SELECT 1 FROM article_topics t WHERE t.article_id = a.id)")
    elif verdict:
        where.append("EXISTS (SELECT 1 FROM article_topics t JOIN topics tp ON tp.id = t.topic_id "
                     "WHERE t.article_id = a.id AND " + " AND ".join(verdict) + ")")
        args += verdict_args

    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT count(*) FROM articles a {sql_where}", args).fetchone()[0]
    pages = max(1, math.ceil(total / PAGE_SIZE))
    page = min(f.page, pages)

    key, direction = article_order(f, public)
    sort_sql, sort_args = ARTICLE_SORTS[key][0], []
    if key == "score":
        sort_sql = ("(SELECT max(t.score) FROM article_topics t JOIN topics tp ON tp.id = t.topic_id "
                    "WHERE t.article_id = a.id" + "".join(f" AND {v}" for v in verdict) + ")")
        sort_args = verdict_args
    order = f"{sort_sql} {direction.upper()}, a.id {direction.upper()}"
    rows = [dict(r) for r in conn.execute(
        f"""
        SELECT a.id, a.title, a.url, a.final_url, a.published_at, a.fetched_at, a.status, a.summary,
               a.rss_summary, s.name AS source
        FROM articles a JOIN sources s ON s.id = a.source_id
        {sql_where}
        ORDER BY {order}
        LIMIT ? OFFSET ?
        """,
        args + sort_args + [PAGE_SIZE, (page - 1) * PAGE_SIZE],
    )]
    attach_verdicts(conn, rows, public)
    return ArticlePage(rows, total, page, pages)


def attach_verdicts(conn: sqlite3.Connection, rows: list[dict], public: bool) -> None:
    """Add row['topics']: the article's per-topic verdicts.

    public: only active topics' verdicts, the chosen ones first, then by score.
    """
    if not rows:
        return
    ids = [r["id"] for r in rows]
    extra = "AND tp.active = 1" if public else ""
    order = f"{WANTED} DESC, t.score DESC, tp.id" if public else "tp.id"
    verdicts: dict[int, list[dict]] = {i: [] for i in ids}
    for v in conn.execute(
        f"""
        SELECT t.article_id, t.topic_id, tp.slug, tp.name, t.score, t.reason, t.tags, t.status,
               t.override, t.duplicate_of, t.triage_score, t.triage_reason, t.rescored_at
        FROM article_topics t JOIN topics tp ON tp.id = t.topic_id
        WHERE t.article_id IN ({",".join("?" * len(ids))}) {extra}
        ORDER BY {order}
        """,
        ids,
    ):
        item = dict(v)
        item["tags"] = json.loads(item["tags"]) if item["tags"] else []
        item["wanted"] = (item["override"] or item["status"]) in ("selected", "include")
        verdicts[v["article_id"]].append(item)
    for r in rows:
        r["topics"] = verdicts[r["id"]]
        r["link"] = r["final_url"] or r["url"]


def article_tags(row: dict, topic_slug: str = "") -> list[str]:
    """The tags of an article's verdicts (only that topic's, if given), sorted, each once."""
    return sorted({t for v in row["topics"] if not topic_slug or v["slug"] == topic_slug for t in v["tags"]})


def sources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, name FROM sources ORDER BY name COLLATE NOCASE").fetchall()


def filter_options(conn: sqlite3.Connection, f: ArticleFilter, period_label, all_label: str) -> dict:
    """(value, label) lists for the filter dropdowns that both sites share."""
    topic_list = topics(conn)
    tags = topic_tags(f.topic) if f.topic else sorted({t for tp in topic_list for t in topic_tags(tp["slug"])})
    return {
        "topic": [(t["slug"], t["name"]) for t in topic_list],
        "tag": [(t, t) for t in tags],
        "source": [(s["id"], s["name"]) for s in sources(conn)],
        "score": [(n, f"{n}+") for n in range(1, 11)],
        "days": [(d, period_label(d)) for d in PERIODS] + [("all", all_label)],
    }
