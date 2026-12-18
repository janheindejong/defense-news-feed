"""Stage 5 (weekly): write each topic's digest for the past week.

Per active topic: takes the articles of the past PERIOD_DAYS that the topic
selected (or that were included by hand), highest score first, that haven't
been in an earlier digest of that topic. The same article can appear in the
digests of several topics. Claude writes the newsletter in two calls:

1. Plan (digest_plan.md): from the summary of every candidate (or its RSS
   snippet), choose the week's themes, up to MAX_TOP top stories and
   MAX_SHORT short items. A top story is one event: its sources (at most
   MAX_SOURCES articles that report it) and at most one context article
   about a related event. The answer is JSON in plan_schema (ids limited to
   the candidates), checked by parse_plan.
2. Write (digest.md): from that plan, the full texts of the top stories'
   sources and context articles, and the summaries of the short items.

So the model sees the whole week, while the request stays about as large as
when it read twenty full texts.

run() takes the topics through the steps together, so the editor-in-chief
(app/chief.py, per division) can work between them: every editor plans, the
editor-in-chief reviews the division's plans, every editor writes, the
editor-in-chief checks the editions (headline, consistency), then they are
stored. A topic without a division skips the editor-in-chief.

Safeguards, since nobody approves the digest before it's sent:
- Fewer than MIN_ARTICLES articles: a short "quiet week" digest without AI.
- The output is validated: it must have a headline, a minimum length, and may
  only link to input articles as (article:ID). Links are then replaced with the
  real URLs, so the digest can't contain invented links. A top story may only
  link its own sources and context article, and only those the model read.
- Re-running in the same edition week (from Friday 00:00, Amsterdam time)
  replaces an unsent digest, but never one that has (partly) been sent.
- Articles whose URL contains a date before the period are left out: Google
  News sometimes reports an old article with a recent publication date.
"""

import calendar
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

import anthropic

from app import chief, gnews, llm, mailer, topics
from app import stats as edition_numbers
from app.db import ROOT, to_iso
from app.topics import Topic

log = logging.getLogger(__name__)

MODEL = "claude-sonnet-5-5"
PERIOD_DAYS = 7
# The plan sees at most this many candidates (as summaries), highest score first.
MAX_CANDIDATES = 120
# A top story has at most this many sources (all read in full), plus at most one context article.
MAX_SOURCES = 4
MAX_TOP = 3
MAX_SHORT = 6
MIN_ARTICLES = 3
# A digest created since Friday 00:00 in this time zone (the timers' zone) is this week's digest.
# Keep it on the weekly timer's day (deploy/systemd/defense-news-weekly.timer).
WEEK_ZONE = ZoneInfo("Europe/Amsterdam")
WEEK_START_DAY = 4  # Friday (Monday = 0)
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


def plan_schema(ids) -> dict:
    """The plan's answer (structured output). Article ids are limited to the
    candidates (`ids`), so the model can't name an article that isn't on its desk.
    Counts are checked in parse_plan."""
    article_id = {"type": "integer", "enum": sorted(ids)}
    article_ids = {"type": "array", "items": article_id}
    return {
        "type": "object",
        "properties": {
            "themes": {"type": "array", "items": {"type": "string"}},
            "top_stories": {
                "type": "array",
                "items": {
                    "type": "object",
                    # context_ids: at most one (checked in parse_plan).
                    "properties": {"source_ids": article_ids, "context_ids": article_ids,
                                   "angle": {"type": "string"}},
                    "required": ["source_ids", "context_ids", "angle"],
                    "additionalProperties": False,
                },
            },
            "short_items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"article_ids": article_ids},
                    "required": ["article_ids"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["themes", "top_stories", "short_items"],
        "additionalProperties": False,
    }


class DigestError(RuntimeError):
    pass


class TopicsFailed(DigestError):
    """Some topics got no digest. The others did: `stats` has them all, `failed` the slugs that failed."""

    def __init__(self, message: str, stats: dict, failed: list[str]):
        super().__init__(message)
        self.stats, self.failed = stats, failed


@dataclass
class TopStory:
    sources: list[int]    # articles that report the event, most informative first
    context: int | None   # one article about a related event, or None
    angle: str

    def article_ids(self) -> list[int]:
        return self.sources + ([self.context] if self.context else [])


@dataclass
class Plan:
    themes: list[str]
    top: list[TopStory]
    short: list[list[int]]  # article ids per short item, main one first
    read: list[int]         # articles read in full: the top stories' sources and context articles with a text

    def article_ids(self) -> list[int]:
        """Every article in the plan, in plan order."""
        ids = [i for story in self.top for i in story.article_ids()] + [i for ids in self.short for i in ids]
        return list(dict.fromkeys(ids))

    def linkable(self, story: TopStory) -> set[int]:
        """The articles a top story may link: its own sources and context article that were read."""
        return set(story.article_ids()) & set(self.read)

    def as_stats(self) -> dict:
        return {"themes": self.themes, "top": [{"sources": s.sources, "context": s.context} for s in self.top],
                "short": self.short, "read": self.read}


@dataclass
class Draft:
    """One topic's edition on its way through the stage (see run)."""
    topic: Topic
    now: datetime
    articles: list
    covered: list = field(default_factory=list)
    plan: Plan | None = None
    headline: str = ""
    body: str = ""  # Markdown without the headline; links as (article:ID) until stored
    used: list[int] = field(default_factory=list)
    notes: dict = field(default_factory=dict)  # the editor-in-chief's (app/chief.py), filed as digests.chief_notes

    @property
    def start(self) -> datetime:
        return self.now - timedelta(days=PERIOD_DAYS)

    @property
    def period(self) -> str:
        return format_period(self.start, self.now)

    @property
    def by_id(self) -> dict:
        return {a["id"]: a for a in self.articles}

    @property
    def quiet(self) -> bool:
        return len(self.articles) < MIN_ARTICLES

    def check(self, body: str, headline: str | None = None) -> tuple[str, str, list[int]]:
        """Check an edition of this draft like the writer's own (check), e.g. after the editor-in-chief's corrections."""
        in_plan = {i: self.by_id[i] for i in self.plan.article_ids()}
        return check(f"# {headline or self.headline}\n\n{body}", in_plan, full_texts=set(self.plan.read),
                     stories=[self.plan.linkable(story) for story in self.plan.top])


def run(conn: sqlite3.Connection, topic: str | None = None) -> dict:
    """Write a digest per topic, all topics step by step, with the editor-in-chief per division in between.

    One topic failing doesn't stop the others; the stage then raises TopicsFailed at the end,
    so the run is marked failed and the admin is alerted. The pipeline still emails the topics
    that got their digest. The editor-in-chief failing doesn't fail a topic: the editors' own
    plans and headlines are used.
    """
    now = datetime.now(timezone.utc)
    stats: dict = {}
    failures: dict[str, str] = {}

    def attempt(t: Topic, step):
        try:
            return step()
        except Exception as e:
            log.exception("%s: digest failed", t.slug)
            failures[t.slug] = f"{type(e).__name__}: {e}"
            return None

    drafts: list[Draft] = []
    for t in topics.active_topics(conn, only=topic):
        draft = attempt(t, lambda: prepare(conn, t, now))
        if draft is None:
            if t.slug not in failures:
                stats[t.slug] = {"skipped": "already sent this week"}
        elif draft.quiet or attempt(t, lambda: plan_edition(conn, draft)) is not None:
            drafts.append(draft)

    chief_stats = {}
    for division, group in chief.groups(drafts).items():
        chief_stats[division] = {"plans": chief.review_plans(conn, division, group, now)}

    written = [d for d in drafts if attempt(d.topic, lambda: write_edition(conn, d)) is not None]

    for division, group in chief.groups(written).items():
        chief_stats.setdefault(division, {})["final"] = chief.final_check(conn, division, group)

    for d in written:
        result = attempt(d.topic, lambda: store(conn, d))
        if result is not None:
            stats[d.topic.slug] = result
    for slug, error in failures.items():
        stats[slug] = {"error": error}
    if chief_stats:
        stats["editor-in-chief"] = chief_stats
    if failures:
        raise TopicsFailed("; ".join(f"{slug}: {e}" for slug, e in failures.items()), stats, list(failures))
    return stats


def digest_topic(conn: sqlite3.Connection, topic: Topic) -> dict:
    """One topic's digest on its own, without the editor-in-chief."""
    draft = prepare(conn, topic, datetime.now(timezone.utc))
    if draft is None:
        return {"skipped": "already sent this week"}
    if not draft.quiet:
        plan_edition(conn, draft)
    write_edition(conn, draft)
    return store(conn, draft)


def prepare(conn: sqlite3.Connection, topic: Topic, now: datetime) -> Draft | None:
    """The topic's candidates and covered stories; None if this week's digest was already sent."""
    if already_sent_this_week(conn, topic.id, now):
        log.info("%s: this week's digest was already sent; nothing to do", topic.slug)
        return None
    draft = Draft(topic=topic, now=now, articles=candidates(conn, topic.id, now - timedelta(days=PERIOD_DAYS), now))
    if not draft.quiet:
        draft.covered = previous_articles(conn, topic.id, replaces=topic.replaces)
    return draft


def plan_edition(conn: sqlite3.Connection, draft: Draft) -> Plan:
    draft.plan = plan_digest(conn, draft.topic, draft.articles, draft.period, draft.covered)
    return draft.plan


def write_edition(conn: sqlite3.Connection, draft: Draft) -> Draft:
    """The edition's text: by the editor from the plan, or the quiet week's list."""
    if draft.quiet:
        draft.headline, draft.body, draft.used = quiet_week(draft.articles)
    else:
        draft.headline, draft.body, draft.used = write_digest(conn, draft.topic, draft.plan, draft.by_id,
                                                              draft.period, draft.covered)
    return draft


def store(conn: sqlite3.Connection, draft: Draft) -> dict:
    """File the edition: real links in, rendered as email, with its articles and the editor-in-chief's notes."""
    topic, now, plan = draft.topic, draft.now, draft.plan
    body_md = real_links(draft.body, draft.by_id)
    model_used = None if draft.quiet else MODEL  # a quiet week isn't written by the model
    subject = f"{topic.subject}, week {now.isocalendar().week}: {draft.headline}"
    numbers = edition_numbers.edition_stats(conn, topic.id, to_iso(draft.start), to_iso(now),
                                            len(plan.read) if plan else 0, model_used)
    body_html = mailer.render_email(subject=subject, title=topic.subject, headline=draft.headline,
                                    period=draft.period, body_md=body_md, week=now.isocalendar().week, stats=numbers)

    with conn:
        digest_id = conn.execute(
            """
            INSERT INTO digests (topic_id, period_start, period_end, subject, body_md, body_html, model_used,
                                 articles_read, chief_notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (topic.id, to_iso(draft.start), to_iso(now), subject, f"# {draft.headline}\n\n{body_md}", body_html,
             model_used, len(plan.read) if plan else 0, json.dumps(draft.notes) if draft.notes else None),
        ).lastrowid
        conn.executemany(
            "INSERT INTO digest_articles (digest_id, article_id, position) VALUES (?, ?, ?)",
            [(digest_id, article_id, position) for position, article_id in enumerate(draft.used, 1)],
        )

    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    preview = PREVIEW_DIR / f"digest-{digest_id}.html"
    preview.write_text(body_html, encoding="utf-8")
    log.info("%s: digest #%d: %r, preview at %s", topic.slug, digest_id, subject, preview)

    stats = {"digest_id": digest_id, "candidates": len(draft.articles), "articles_used": len(draft.used),
             "preview": str(preview)}
    if plan:
        stats |= {"full_texts": len(plan.read), "plan": plan.as_stats()}
    return stats


def week_start(now: datetime) -> datetime:
    """The latest Friday 00:00 (Amsterdam time) at or before now, in UTC: the start of the edition week.
    A fixed week rather than "the last few days", so last week's edition never counts as this week's,
    even when it was made a day late."""
    local = now.astimezone(WEEK_ZONE)
    start = (local - timedelta(days=(local.weekday() - WEEK_START_DAY) % 7)).date()
    return datetime(start.year, start.month, start.day, tzinfo=WEEK_ZONE).astimezone(timezone.utc)


def already_sent_this_week(conn: sqlite3.Connection, topic_id: int, now: datetime) -> bool:
    """True if this week's digest of the topic went out. An unsent one is deleted, to be regenerated."""
    recent = conn.execute(
        "SELECT id, sent_at FROM digests WHERE topic_id = ? AND created_at >= ? ORDER BY id DESC LIMIT 1",
        (topic_id, to_iso(week_start(now))),
    ).fetchone()
    if recent is None:
        return False

    if recent["sent_at"]:
        return True

    log.info("replacing unsent digest #%d", recent["id"])
    with conn:
        conn.execute("DELETE FROM sends WHERE digest_id = ?", (recent["id"],))
        conn.execute("DELETE FROM digests WHERE id = ?", (recent["id"],))  # cascades to digest_articles
    return False


def candidates(conn: sqlite3.Connection, topic_id: int, start: datetime, end: datetime) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT a.id, a.title, a.url, a.final_url, a.published_at, t.score AS relevance_score,
               t.reason AS relevance_reason, t.tags, a.full_text, a.summary, a.rss_summary, a.status,
               s.name AS source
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
    return fresh[:MAX_CANDIDATES]


def previous_articles(conn: sqlite3.Connection, topic_id: int, now: datetime | None = None,
                      days: int = PREVIOUS_DAYS, replaces: tuple[str, ...] = ()) -> list[sqlite3.Row]:
    """Articles used in the editions of the past `days` days, newest first.

    Given to the model so it doesn't report a story again that an earlier edition
    already covered, even when this week's article about it is a different one.

    Counted are sent (or partly sent) editions of this topic and of the topics it
    replaces (Replaces in topics.md: inactive predecessors whose readers moved to
    it, as Autonomous Systems was split into the three service topics). Other
    topics' editions never count. Unsent drafts don't count: nobody has read them.
    """
    now = now or datetime.now(timezone.utc)
    slugs = list(replaces)
    return conn.execute(
        """
        SELECT a.id, a.title, a.summary, a.rss_summary, s.name AS source, d.created_at AS edition_date
        FROM digests d
        JOIN digest_articles da ON da.digest_id = d.id
        JOIN articles a ON a.id = da.article_id
        JOIN sources s ON s.id = a.source_id
        WHERE (d.topic_id = ?
               OR d.topic_id IN (SELECT id FROM topics WHERE slug IN (SELECT value FROM json_each(?))))
          AND d.created_at >= ?
          AND d.sent_at IS NOT NULL
        ORDER BY d.created_at DESC, d.id DESC, da.position
        """,
        (topic_id, json.dumps(slugs), to_iso(now - timedelta(days=days))),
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


def ask(client, system: str, request: str, model: str | None = None, **extra):
    """One streamed call (the editor's Sonnet, unless model says otherwise), with server-side fallback on a refusal."""
    with client.beta.messages.stream(
        model=model or MODEL,
        max_tokens=32000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=system,
        messages=[{"role": "user", "content": request}],
        **extra,
    ) as stream:
        return stream.get_final_message()


def with_attempts(step: str, call):
    """Run call() up to ATTEMPTS times; retry on temporary API errors and on DigestError."""
    last_error = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return call()
        except anthropic.APIError as e:
            if not llm.is_temporary(e):
                raise
            last_error = e
            log.warning("%s attempt %d failed: %s", step, attempt, e)
        except DigestError as e:
            last_error = e
            log.warning("%s attempt %d rejected: %s", step, attempt, e)
    raise DigestError(f"no valid {step} after {ATTEMPTS} attempts: {last_error}")


def record(conn: sqlite3.Connection, stage: str, topic: Topic, response) -> None:
    """File the call's tokens, priced as the model that answered (a fallback may have run)."""
    llm.record_usage(conn, stage, getattr(response, "model", None) or MODEL, response.usage, topic_id=topic.id)


def plan_digest(conn: sqlite3.Connection, topic: Topic, articles, period: str, covered=()) -> Plan:
    """Call 1: choose the edition's stories from the summaries of all candidates."""
    system = topic.render("digest_plan", period=period, max_sources=str(MAX_SOURCES))
    request = format_plan_request(articles, covered)
    by_id = {a["id"]: a for a in articles}
    client = llm.client()

    def call():
        response = ask(client, system, request, output_config={
            "effort": "high", "format": {"type": "json_schema", "schema": plan_schema(by_id)}})
        record(conn, "digest_plan", topic, response)
        if response.stop_reason != "end_turn":
            raise DigestError(f"plan stop_reason {response.stop_reason}")
        plan = parse_plan(llm.response_text(response), by_id)
        log.info("%s: plan %s", topic.slug, json.dumps(plan.as_stats()))
        return plan

    return with_attempts("plan", call)


def parse_plan(text: str, by_id: dict) -> Plan:
    """Check the plan against the candidates: known ids, counts, a full text for each top story.

    Every top story's sources and context article that have a full text are read in full.
    """
    try:
        data = json.loads(text)
        top_items, short_items = data["top_stories"], data["short_items"]
        themes = [str(t) for t in data["themes"]]
    except (ValueError, KeyError, TypeError) as e:
        raise DigestError(f"plan isn't valid JSON in the schema: {e}") from e

    def known(ids) -> list[int]:
        """The ids that are candidates. The schema allows only those, but
        should one slip through, it's left out rather than failing the plan."""
        ids = list(dict.fromkeys(int(i) for i in ids))
        for i in ids:
            if i not in by_id:
                log.warning("plan uses unknown article %d; leaving it out", i)
        return [i for i in ids if i in by_id]

    def has_text(i: int) -> bool:
        return bool(by_id[i]["full_text"])

    try:
        top_items = [(known(item["source_ids"]), known(item.get("context_ids") or []), str(item["angle"]).strip())
                     for item in top_items]
        short_items = [known(item["article_ids"]) for item in short_items]
    except (KeyError, TypeError, ValueError) as e:
        raise DigestError(f"plan isn't valid JSON in the schema: {e}") from e
    top_items = [item for item in top_items if item[0]]
    short_items = [ids for ids in short_items if ids]

    if not 1 <= len(top_items) <= MAX_TOP:
        raise DigestError(f"plan has {len(top_items)} top stories (1 to {MAX_TOP})")
    if len(short_items) > MAX_SHORT:
        raise DigestError(f"plan has {len(short_items)} short items (at most {MAX_SHORT})")

    seen: set[int] = set()

    def item_ids(ids: list[int]) -> list[int]:
        for i in ids:
            if i in seen:
                raise DigestError(f"plan puts article {i} in two items")
            seen.add(i)
        return ids

    top = []
    for sources, contexts, angle in top_items:
        if len(sources) > MAX_SOURCES:
            log.warning("plan gives a top story %d sources; keeping the first %d", len(sources), MAX_SOURCES)
            sources = sources[:MAX_SOURCES]
        if not any(has_text(i) for i in sources):
            raise DigestError(f"top story {sources} has no source with a full text")
        if len(contexts) > 1:
            log.warning("plan gives a top story %d context articles; keeping the first", len(contexts))
        context = contexts[0] if contexts else None
        if context is not None and (context in sources or not has_text(context)):
            log.warning("context article %d is a source or has no full text; leaving it out", context)
            context = None
        top.append(TopStory(sources=item_ids(sources), context=item_ids([context])[0] if context else None,
                            angle=angle))
    short = [item_ids(ids) for ids in short_items]
    read = [i for story in top for i in story.article_ids() if has_text(i)]
    return Plan(themes=themes, top=top, short=short, read=read)


def write_digest(conn: sqlite3.Connection, topic: Topic, plan: Plan, by_id: dict, period: str, covered=()):
    """Call 2: write the edition from the plan, its full texts and the other articles' summaries.

    Returns the checked (headline, body, used); the body's links are still (article:ID), see real_links.
    """
    system = topic.render("digest", period=period)
    request = format_write_request(plan, by_id, covered)
    in_plan = {i: by_id[i] for i in plan.article_ids()}
    client = llm.client()

    def call():
        response = ask(client, system, request, output_config={"effort": "high"})
        record(conn, "digest_write", topic, response)
        if response.stop_reason != "end_turn":
            raise DigestError(f"stop_reason {response.stop_reason}")
        return check(llm.response_text(response), in_plan, full_texts=set(plan.read),
                     stories=[plan.linkable(story) for story in plan.top])

    return with_attempts("digest", call)


def format_covered(covered) -> str:
    lines = ["# Already covered in earlier editions", ""]
    if covered:
        lines.append("These stories were in this newsletter's previous editions. Don't report them again (see the rules).")
        lines.append("")
        for c in covered:
            summary = (c["summary"] or c["rss_summary"] or "").strip()
            if len(summary) > PREVIOUS_SUMMARY_CHARS:
                summary = summary[:PREVIOUS_SUMMARY_CHARS].rsplit(" ", 1)[0] + "…"
            line = f"- [{(c['edition_date'] or '')[:10]} edition] {c['title']} ({c['source']})"
            lines.append(line + (f": {summary}" if summary else ""))
    else:
        lines.append("(none: this is the newsletter's first edition)")
    return "\n".join(lines)


def format_article(a, full_text: bool) -> str:
    """One article for a request: its facts, then the full text, its summary or the feed's snippet."""
    if full_text and a["full_text"]:
        content = f"full text:\n{a['full_text']}"
    elif a["summary"]:
        content = f"full text: {'available' if a['full_text'] else 'unavailable'}\nsummary:\n{a['summary']}"
    else:
        availability = "available" if a["full_text"] else "unavailable"
        content = f"full text: {availability}\nsnippet only:\n{a['rss_summary'] or a['title']}"
    return (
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


def format_plan_request(articles, covered=()) -> str:
    parts = [format_covered(covered), f"# This week's articles ({len(articles)})\n"]
    parts += [format_article(a, full_text=False) for a in articles]
    return "\n\n".join(parts)


def format_write_request(plan: Plan, by_id: dict, covered=()) -> str:
    lines = ["# The editor's plan", "", "Themes of the week:"]
    lines += [f"- {t}" for t in plan.themes] or ["- (none given)"]
    lines += ["", "Top stories (one event each):"]
    for n, story in enumerate(plan.top, 1):
        sources = ", ".join(map(str, story.sources))
        context = f"; context article {story.context}" if story.context else "; no context article"
        lines.append(f"{n}. sources {sources}{context}. Angle: {story.angle}")
    lines += ["", "Short items (main article first):"]
    lines += [f"{n}. articles {', '.join(map(str, ids))}" for n, ids in enumerate(plan.short, 1)] or ["(none)"]
    read = set(plan.read)
    ids = plan.article_ids()
    parts = ["\n".join(lines), format_covered(covered), f"# The articles in the plan ({len(ids)})\n"]
    parts += [format_article(by_id[i], full_text=i in read) for i in ids]
    return "\n\n".join(parts)


def validate(text: str, by_id: dict, full_texts: set[int] | None = None,
             stories: list[set[int]] | None = None) -> tuple[str, str, list[int]]:
    """check, then replace the (article:ID) links with real URLs."""
    headline, body, used = check(text, by_id, full_texts, stories)
    return headline, real_links(body, by_id), used


def real_links(body: str, by_id: dict) -> str:
    """The (article:ID) links as the articles' real URLs (final_url, else url)."""
    def real_link(match):
        article = by_id[int(match.group(1))]
        return f"]({article['final_url'] or article['url']})"
    return ARTICLE_LINK.sub(real_link, body)


def check(text: str, by_id: dict, full_texts: set[int] | None = None,
          stories: list[set[int]] | None = None) -> tuple[str, str, list[int]]:
    """Check the model output: (headline, body with its (article:ID) links, the articles linked in order).

    With full_texts, the top stories (everything before "## Kort") may only link
    to those articles: a top story is never written from a summary alone.
    With stories (per top story of the plan, the articles it may link), each top
    story ("**[Title](article:ID).** ...") links only the articles of one of them:
    no story borrows another item's article.
    """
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
    if full_texts is not None:
        top_part = re.split(r"^## Kort\b", body, maxsplit=1, flags=re.M)[0]
        for match in ARTICLE_LINK.finditer(top_part):
            if int(match.group(1)) not in full_texts:
                raise DigestError(f"top story links article {match.group(1)}, whose full text wasn't read")
    if stories is not None:
        check_story_links(body, stories)
    return headline, body, used


TOP_STORY_START = re.compile(r"^\*\*\[[^\]]*\]\(article:(\d+)\)", re.M)


def check_story_links(body: str, stories: list[set[int]]) -> None:
    """Each top story links only the articles of the plan's story that its title links."""
    section = re.split(r"^## Kort\b", body, maxsplit=1, flags=re.M)[0]
    heading = re.search(r"^## ", section, flags=re.M)  # the top stories' section; not the lead before it
    section = section[heading.start():] if heading else ""
    if re.search(r"^\*\*(?!\[)", section, flags=re.M):
        raise DigestError("a top story's title isn't a link to its main source")
    starts = list(TOP_STORY_START.finditer(section))
    for n, start in enumerate(starts):
        end = starts[n + 1].start() if n + 1 < len(starts) else len(section)
        title_id = int(start[1])
        allowed = next((ids for ids in stories if title_id in ids), None)
        if allowed is None:
            raise DigestError(f"a top story's title links article {title_id}, which isn't a read source of the plan")
        for match in ARTICLE_LINK.finditer(section, start.start(), end):
            if int(match[1]) not in allowed:
                raise DigestError(f"the top story of article {title_id} links article {match[1]}, "
                                  "which belongs to another item")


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
