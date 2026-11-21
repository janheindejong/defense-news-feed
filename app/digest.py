"""Stage 5 (weekly): write each topic's digest for the past week.

Per active topic: takes the articles of the past PERIOD_DAYS that the topic
selected (or that were included by hand), highest score first, that haven't
been in an earlier digest of that topic, and has Claude write the newsletter
from their full text with the topic's digest prompt. The same article can
appear in the digests of several topics.

Safeguards, since nobody approves the digest before it's sent:
- Fewer than MIN_ARTICLES articles: a short "quiet week" digest without AI.
- The output is validated: it must have a headline, a minimum length, and may
  only link to input articles as (article:ID). Links are then replaced with the
  real URLs, so the digest can't contain invented links.
- Re-running in the same week replaces an unsent digest, but never one that
  has (partly) been sent.
- Articles whose URL contains a date before the period are left out: Google
  News sometimes reports an old article with a recent publication date.
"""

import calendar
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import anthropic

from app import gnews, llm, mailer, topics
from app.db import ROOT, to_iso
from app.topics import Topic

log = logging.getLogger(__name__)

MODEL = "claude-sonnet-5-5"
PERIOD_DAYS = 7
MAX_ARTICLES = 20
MIN_ARTICLES = 3
# A digest created less than this long ago counts as this week's digest.
SAME_WEEK_DAYS = 6
MIN_BODY_CHARS = 400
# The articles of the feed's (sent) editions of this many past days are listed
# in the request, so the model doesn't report the same story twice.
PREVIOUS_DAYS = 28
PREVIOUS_SUMMARY_CHARS = 300
ATTEMPTS = 2

DUTCH_MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]

PREVIEW_DIR = ROOT / "data" / "digests"
ARTICLE_LINK = re.compile(r"\]\(article:(\d+)\)")
ANY_LINK = re.compile(r"\]\((?!article:\d+\))[^)]*\)")
RAW_URL = re.compile(r"https?://")
# Dates in URL paths: 2026/10/29, 2026-10-29, 20261029.
URL_DATE_YMD = re.compile(r"(?<!\d)(20\d{2})([-/._]?)(\d{2})\2(\d{2})(?!\d)")
# 01.06.2026, 01-06-2026.
URL_DATE_DMY = re.compile(r"(?<!\d)(\d{2})([-.])(\d{2})\2(20\d{2})(?!\d)")
# 2026/10/some-title (no day).
URL_DATE_YM = re.compile(r"(?<!\d)(20\d{2})/(\d{2})(?=/)")


class DigestError(RuntimeError):
    pass


def run(conn: sqlite3.Connection, topic: str | None = None) -> dict:
    """Write a digest per topic. One topic failing doesn't stop the others; the stage
    then raises at the end, so the run is marked failed and the admin is alerted."""
    stats, errors = {}, []
    for t in topics.active_topics(conn, only=topic):
        try:
            stats[t.slug] = digest_topic(conn, t)
        except Exception as e:
            log.exception("%s: digest failed", t.slug)
            stats[t.slug] = {"error": f"{type(e).__name__}: {e}"}
            errors.append(f"{t.slug}: {type(e).__name__}: {e}")
    if errors:
        raise DigestError("; ".join(errors))
    return stats


def digest_topic(conn: sqlite3.Connection, topic: Topic) -> dict:
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=PERIOD_DAYS)

    if already_sent_this_week(conn, topic.id, now):
        log.info("%s: this week's digest was already sent; nothing to do", topic.slug)
        return {"skipped": "already sent this week"}

    articles = candidates(conn, topic.id, start, now)
    period = format_period(start, now)

    if len(articles) < MIN_ARTICLES:
        headline, body_md, used = quiet_week(articles)
        model_used, usage = None, None
    else:
        covered = previous_articles(conn, topic.id)
        headline, body_md, used, usage = write_digest(topic, articles, period, covered)
        model_used = MODEL

    subject = f"{topic.subject}, week {now.isocalendar().week}: {headline}"
    body_html = mailer.render_email(subject=subject, title=topic.subject, headline=headline,
                                    period=period, body_md=body_md)

    with conn:
        digest_id = conn.execute(
            """
            INSERT INTO digests (topic_id, period_start, period_end, subject, body_md, body_html, model_used,
                                 articles_read)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (topic.id, to_iso(start), to_iso(now), subject, f"# {headline}\n\n{body_md}", body_html, model_used,
             articles_read(articles) if model_used else 0),  # a quiet week isn't written by the model
        ).lastrowid
        conn.executemany(
            "INSERT INTO digest_articles (digest_id, article_id, position) VALUES (?, ?, ?)",
            [(digest_id, article_id, position) for position, article_id in enumerate(used, 1)],
        )

    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    preview = PREVIEW_DIR / f"digest-{digest_id}.html"
    preview.write_text(body_html, encoding="utf-8")
    log.info("%s: digest #%d: %r, preview at %s", topic.slug, digest_id, subject, preview)

    stats = {"digest_id": digest_id, "candidates": len(articles), "articles_used": len(used), "preview": str(preview)}
    if usage:
        stats |= {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens}
    return stats


def already_sent_this_week(conn: sqlite3.Connection, topic_id: int, now: datetime) -> bool:
    """True if this week's digest of the topic went out. An unsent one is deleted, to be regenerated."""
    recent = conn.execute(
        "SELECT id, status FROM digests WHERE topic_id = ? AND created_at >= ? ORDER BY id DESC LIMIT 1",
        (topic_id, to_iso(now - timedelta(days=SAME_WEEK_DAYS))),
    ).fetchone()
    if recent is None:
        return False

    sent = recent["status"] == "sent" or conn.execute(
        "SELECT 1 FROM sends WHERE digest_id = ? AND status = 'sent'", (recent["id"],)
    ).fetchone()
    if sent:
        return True

    log.info("replacing unsent digest #%d", recent["id"])
    with conn:
        conn.execute("DELETE FROM sends WHERE digest_id = ?", (recent["id"],))
        conn.execute("DELETE FROM digests WHERE id = ?", (recent["id"],))  # cascades to digest_articles
    return False


def articles_read(articles: list[sqlite3.Row]) -> int:
    """How many candidates went to the model with their full text (shown on the reader site)."""
    return sum(1 for a in articles if a["full_text"])


def candidates(conn: sqlite3.Connection, topic_id: int, start: datetime, end: datetime) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT a.id, a.title, a.url, a.final_url, a.published_at, t.score AS relevance_score,
               t.reason AS relevance_reason, t.tags, a.full_text, a.rss_summary, a.status, s.name AS source
        FROM articles a
        JOIN sources s ON s.id = a.source_id
        JOIN article_topics t ON t.article_id = a.id AND t.topic_id = ?
        WHERE a.status IN ('extracted', 'failed')
          AND COALESCE(t.override, t.status) IN ('selected', 'include')
          AND COALESCE(a.published_at, a.fetched_at) >= ? AND COALESCE(a.published_at, a.fetched_at) < ?
          AND a.id NOT IN (SELECT da.article_id FROM digest_articles da
                           JOIN digests d ON d.id = da.digest_id WHERE d.topic_id = ?)
        ORDER BY t.override IS NOT 'include', t.score DESC, a.published_at DESC
        """,
        (topic_id, to_iso(start), to_iso(end), topic_id),
    ).fetchall()

    fresh = []
    for row in rows:
        published = url_date(row["final_url"] or row["url"])
        if published and published < start.date():
            log.info("leaving out #%d: URL is dated %s (%s)", row["id"], published, row["title"])
        else:
            fresh.append(row)
    return fresh[:MAX_ARTICLES]


def previous_articles(conn: sqlite3.Connection, topic_id: int, now: datetime | None = None,
                      days: int = PREVIOUS_DAYS) -> list[sqlite3.Row]:
    """Articles used in the editions of the past `days` days, newest first.

    Given to the model so it doesn't report a story again that an earlier edition
    already covered, even when this week's article about it is a different one.

    Counted are sent (or partly sent) editions of this feed and of inactive feeds:
    an inactive feed is a predecessor whose readers moved on (Autonomous Systems
    was split into the three service feeds). Unsent drafts don't count: nobody
    has read them.
    """
    now = now or datetime.now(timezone.utc)
    return conn.execute(
        """
        SELECT a.id, a.title, a.summary, a.rss_summary, s.name AS source, d.created_at AS edition_date
        FROM digests d
        JOIN digest_articles da ON da.digest_id = d.id
        JOIN articles a ON a.id = da.article_id
        JOIN sources s ON s.id = a.source_id
        WHERE (d.topic_id = ? OR d.topic_id IN (SELECT id FROM topics WHERE active = 0))
          AND d.created_at >= ?
          AND (d.status = 'sent' OR EXISTS (SELECT 1 FROM sends x WHERE x.digest_id = d.id AND x.status = 'sent'))
        ORDER BY d.created_at DESC, d.id DESC, da.position
        """,
        (topic_id, to_iso(now - timedelta(days=days))),
    ).fetchall()


def url_date(url: str) -> date | None:
    """The date in an article URL, if any; for year/month URLs the last day of that month."""
    if gnews.is_google_news(url):
        return None  # the path is an encoded id, any digits in it are meaningless
    path = urlsplit(url).path

    def valid(year: str, month: str, day: str | None) -> date | None:
        try:
            last = calendar.monthrange(int(year), int(month))[1]
            return date(int(year), int(month), int(day) if day else last)
        except ValueError:
            return None

    candidates = [valid(m[1], m[3], m[4]) for m in URL_DATE_YMD.finditer(path)]
    candidates += [valid(m[4], m[3], m[1]) for m in URL_DATE_DMY.finditer(path)]
    candidates += [valid(m[1], m[2], None) for m in URL_DATE_YM.finditer(path)]
    return next((d for d in candidates if d), None)


def write_digest(topic: Topic, articles, period: str, covered=()):
    system = topic.render("digest", period=period)
    request = format_request(articles, covered)
    by_id = {a["id"]: a for a in articles}
    client = llm.client()

    last_error = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with client.beta.messages.stream(
                model=MODEL,
                max_tokens=32000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "high"},
                system=system,
                messages=[{"role": "user", "content": request}],
            ) as stream:
                response = stream.get_final_message()
        except anthropic.APIError as e:
            if not llm.is_temporary(e):
                raise
            last_error = e
            log.warning("digest attempt %d failed: %s", attempt, e)
            continue

        try:
            if response.stop_reason != "end_turn":
                raise DigestError(f"stop_reason {response.stop_reason}")
            headline, body_md, used = validate(llm.response_text(response), by_id)
        except DigestError as e:
            last_error = e
            log.warning("digest attempt %d rejected: %s", attempt, e)
            continue

        return headline, body_md, used, response.usage

    raise DigestError(f"no valid digest after {ATTEMPTS} attempts: {last_error}")


def format_request(articles, covered=()) -> str:
    lines = ["# Already covered in earlier editions", ""]
    if covered:
        lines.append("These stories were in the feed's previous editions. Don't report them again (see the rules).")
        lines.append("")
        for c in covered:
            summary = (c["summary"] or c["rss_summary"] or "").strip()
            if len(summary) > PREVIOUS_SUMMARY_CHARS:
                summary = summary[:PREVIOUS_SUMMARY_CHARS].rsplit(" ", 1)[0] + "…"
            line = f"- [{(c['edition_date'] or '')[:10]} edition] {c['title']} ({c['source']})"
            lines.append(line + (f": {summary}" if summary else ""))
    else:
        lines.append("(none: this is the feed's first edition)")

    parts = ["\n".join(lines), f"# This week's articles ({len(articles)})\n"]
    for a in articles:
        if a["status"] == "extracted":
            content = f"full text:\n{a['full_text']}"
        else:
            content = f"snippet only (full text unavailable):\n{a['rss_summary'] or a['title']}"
        parts.append(
            f'<article id="{a["id"]}">\n'
            f"title: {a['title']}\n"
            f"source: {a['source']}\n"
            f"published: {(a['published_at'] or 'unknown')[:10]}\n"
            f"score: {a['relevance_score']}\n"
            f"screening note: {a['relevance_reason']}\n"
            f"tags: {a['tags']}\n"
            f"{content}\n"
            f"</article>"
        )
    return "\n\n".join(parts)


def validate(text: str, by_id: dict) -> tuple[str, str, list[int]]:
    """Check the model output and replace (article:ID) links with real URLs."""
    first_line, _, body = text.partition("\n")
    if not first_line.startswith("# "):
        raise DigestError("output doesn't start with a '# ' headline")
    headline, body = first_line[2:].strip(), body.strip()

    if len(body) < MIN_BODY_CHARS:
        raise DigestError(f"body too short ({len(body)} chars)")
    if ANY_LINK.search(body) or RAW_URL.search(body):
        raise DigestError("output contains links that aren't article:ID references")

    used: list[int] = []
    for match in ARTICLE_LINK.finditer(body):
        article_id = int(match.group(1))
        if article_id not in by_id:
            raise DigestError(f"link to unknown article {article_id}")
        if article_id not in used:
            used.append(article_id)
    if not used:
        raise DigestError("digest doesn't link to any article")

    def real_link(match):
        article = by_id[int(match.group(1))]
        return f"]({article['final_url'] or article['url']})"

    return headline, ARTICLE_LINK.sub(real_link, body), used


def quiet_week(articles) -> tuple[str, str, list[int]]:
    lines = ["Deze week waren er weinig relevante artikelen, daarom geen volledige digest."]
    if articles:
        lines.append("\nDe artikelen die wel door de selectie kwamen:\n")
        lines += [f"- [{a['title']}]({a['final_url'] or a['url']}) *({a['source']})*" for a in articles]
    return "Rustige week", "\n".join(lines), [a["id"] for a in articles]


def format_period(start: datetime, end: datetime) -> str:
    """Dutch date range, e.g. '26 okt – 1 nov 2026'."""
    def day(d: datetime, year: bool) -> str:
        return f"{d.day} {DUTCH_MONTHS[d.month - 1]}" + (f" {d.year}" if year else "")

    return f"{day(start, start.year != end.year)} – {day(end, True)}"
