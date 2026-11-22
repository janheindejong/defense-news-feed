"""Stage 2: score new articles for relevance with Claude, once per topic.

For each active topic, the recent articles that topic hasn't scored yet are sent
in batches (title, source, date, RSS snippet) with the topic's own context and
triage prompt. Each gets a score, a reason and tags from the topic's tag list,
stored in article_topics; scoring at least SELECT_THRESHOLD means 'selected'
for that topic, otherwise 'rejected'. Duplicates of a story the topic already
selected are rejected but keep their score.

Afterwards the shared articles.status is updated: 'selected' (so the extract
stage downloads it) when any topic selected the article, 'rejected' once every
active topic has scored it and none wants it.
"""

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Literal

import anthropic
from pydantic import BaseModel

from app import llm, topics
from app.db import to_iso
from app.topics import Topic

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
BATCH_SIZE = 20
SELECT_THRESHOLD = 6
# Already selected articles from this period are shown to the model for duplicate detection.
DUPLICATE_WINDOW_DAYS = 7
SNIPPET_CHARS = 600
# A topic only scores articles fetched this recently, so a newly added topic
# scores about the last week and not the whole history. A digest covers the
# past 7 days, so older articles could never reach one; the extra day is margin
# for a collection that runs late.
SCORE_WINDOW_DAYS = 8

TAG_LINE = re.compile(r"^- `([a-z0-9-]+)`:", re.M)


class TriageError(RuntimeError):
    """A batch without usable scores. usage is set when the model did answer: those tokens are billed."""

    def __init__(self, message: str, usage=None):
        super().__init__(message)
        self.usage = usage


def run(conn: sqlite3.Connection, topic: str | None = None) -> dict:
    client = llm.client()
    stats = {}
    for t in topics.active_topics(conn, only=topic):
        stats[t.slug] = triage_topic(conn, client, t)
    stats["articles"] = update_article_status(conn)
    return stats


def triage_topic(conn: sqlite3.Connection, client, topic: Topic) -> dict:
    today = datetime.now(timezone.utc)
    system = topic.render("triage", today=f"{today.day} {today:%B %Y}")
    result_model = build_result_model(parse_tags(system))

    cutoff = to_iso(today - timedelta(days=SCORE_WINDOW_DAYS))
    rows = conn.execute(
        """
        SELECT a.id, s.name AS source, a.published_at, a.title, a.rss_summary
        FROM articles a JOIN sources s ON s.id = a.source_id
        WHERE a.fetched_at >= ?
          AND NOT EXISTS (SELECT 1 FROM article_topics t WHERE t.article_id = a.id AND t.topic_id = ?)
        ORDER BY a.published_at IS NULL, a.published_at, a.id
        """,
        (cutoff, topic.id),
    ).fetchall()

    stats = {"articles": len(rows), "selected": 0, "rejected": 0, "duplicates": 0,
             "unscored": 0, "batches_failed": 0, "input_tokens": 0, "output_tokens": 0}

    # Oldest first, so the original report of a story is selected before its repeats.
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start:start + BATCH_SIZE]
        recent = recently_selected(conn, topic.id)
        try:
            scores, usage = score_batch(client, system, result_model, batch, recent)
        except (TriageError, anthropic.RateLimitError, anthropic.APIConnectionError) as e:
            llm.record_usage(conn, "triage", MODEL, getattr(e, "usage", None), topic_id=topic.id)
            log.warning("%s: batch at %d failed: %s", topic.slug, start, e)
            stats["batches_failed"] += 1
            continue
        except anthropic.APIStatusError as e:
            if e.status_code < 500:
                raise  # bad key, bad request: a configuration problem, stop the run
            log.warning("%s: batch at %d failed: %s", topic.slug, start, e)
            stats["batches_failed"] += 1
            continue

        llm.record_usage(conn, "triage", MODEL, usage, topic_id=topic.id)
        stats["input_tokens"] += usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        stats["output_tokens"] += usage.output_tokens

        counts = save_scores(conn, topic.id, batch, scores, {r["id"] for r in recent})
        for key, value in counts.items():
            stats[key] += value
        log.info("%s: batch %d/%d: %s", topic.slug, start // BATCH_SIZE + 1, -(-len(rows) // BATCH_SIZE), counts)

    return stats


def parse_tags(prompt: str) -> list[str]:
    tags = TAG_LINE.findall(prompt)
    if not tags:
        raise ValueError("triage.md: no tags found under '# Tags'")
    return tags


def build_result_model(tags: list[str]) -> type[BaseModel]:
    """The structured-output schema; the tag list comes from triage.md."""
    Tag = Literal[tuple(tags)]

    class ArticleScore(BaseModel):
        id: int
        score: int
        reason: str
        tags: list[Tag]
        duplicate_of: int | None

    class TriageResult(BaseModel):
        articles: list[ArticleScore]

    return TriageResult


def recently_selected(conn: sqlite3.Connection, topic_id: int) -> list[sqlite3.Row]:
    """Articles this topic selected (or included by hand) in the past week, for duplicate detection."""
    cutoff = to_iso(datetime.now(timezone.utc) - timedelta(days=DUPLICATE_WINDOW_DAYS))
    return conn.execute(
        """
        SELECT a.id, a.title FROM articles a JOIN article_topics t ON t.article_id = a.id
        WHERE t.topic_id = ? AND COALESCE(t.override, t.status) IN ('selected', 'include')
          AND COALESCE(a.published_at, a.fetched_at) >= ?
        ORDER BY a.id
        """,
        (topic_id, cutoff),
    ).fetchall()


def score_batch(client, system, result_model, batch, recent):
    return ask(client, system, result_model, format_request(batch, recent))


def ask(client, system: str, result_model: type[BaseModel], request: str):
    """One scoring call (also used by the rescore stage): the parsed entries and the usage."""
    response = client.messages.parse(
        model=MODEL,
        max_tokens=8000,
        output_config={"effort": "low"},
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": request}],
        output_format=result_model,
    )

    if response.stop_reason == "refusal":
        raise TriageError(f"model refused the batch ({response.stop_details})", response.usage)
    if response.stop_reason == "max_tokens":
        raise TriageError("response hit max_tokens", response.usage)
    if response.parsed_output is None:
        raise TriageError("no structured output in response", response.usage)

    return response.parsed_output.articles, response.usage


def format_request(batch, recent) -> str:
    parts = ["# Already selected in the past week\n"]
    if recent:
        parts += [f"- [{r['id']}] {r['title']}" for r in recent]
    else:
        parts.append("(none)")

    parts.append(f"\n# Articles to score ({len(batch)})\n")
    for row in batch:
        snippet = (row["rss_summary"] or "")[:SNIPPET_CHARS]
        parts.append(
            f'<article id="{row["id"]}">\n'
            f"source: {row['source']}\n"
            f"published: {row['published_at'] or 'unknown'}\n"
            f"title: {row['title']}\n"
            f"snippet: {snippet or '(none)'}\n"
            f"</article>"
        )
    return "\n".join(parts)


def save_scores(conn, topic_id: int, batch, scores, recent_ids: set[int]) -> dict:
    batch_ids = {r["id"] for r in batch}
    by_id = {s.id: s for s in scores if s.id in batch_ids}
    counts = {"selected": 0, "rejected": 0, "duplicates": 0, "unscored": len(batch_ids - by_id.keys())}

    with conn:
        for article_id, s in by_id.items():
            score = max(0, min(10, s.score))
            duplicate_of = valid_duplicate(s, by_id, recent_ids)
            selected = score >= SELECT_THRESHOLD and duplicate_of is None

            conn.execute(
                """
                INSERT INTO article_topics (article_id, topic_id, score, reason, tags, status, duplicate_of)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (article_id, topic_id) DO NOTHING
                """,
                (article_id, topic_id, score, s.reason, json.dumps(sorted(set(s.tags))),
                 "selected" if selected else "rejected", duplicate_of),
            )
            counts["selected" if selected else "rejected"] += 1
            counts["duplicates"] += duplicate_of is not None

    # Articles the model skipped get no row and are retried on the next run.
    return counts


def update_article_status(conn: sqlite3.Connection) -> dict:
    """Set the shared articles.status from the per-topic verdicts.

    - new or rejected → selected: a topic selected it (or it was included by hand),
      so the extract stage downloads it. A rejected article can come back when a
      newly added topic wants it.
    - new → rejected: every active topic scored it and none wants it, or it is
      older than SCORE_WINDOW_DAYS (no topic will score it any more).
    Extracted and failed articles are never changed.
    """
    cutoff = to_iso(datetime.now(timezone.utc) - timedelta(days=SCORE_WINDOW_DAYS))
    wanted = """EXISTS (SELECT 1 FROM article_topics t WHERE t.article_id = articles.id
                         AND COALESCE(t.override, t.status) IN ('selected', 'include'))"""
    with conn:
        selected = conn.execute(
            f"UPDATE articles SET status = 'selected' WHERE status IN ('new', 'rejected') AND {wanted}"
        ).rowcount
        rejected = conn.execute(
            f"""
            UPDATE articles SET status = 'rejected'
            WHERE status = 'new' AND NOT {wanted}
              AND (fetched_at < ? OR NOT EXISTS (
                  SELECT 1 FROM topics tp WHERE tp.active = 1 AND NOT EXISTS (
                      SELECT 1 FROM article_topics t WHERE t.article_id = articles.id AND t.topic_id = tp.id)))
            """,
            (cutoff,),
        ).rowcount
    return {"selected": selected, "rejected": rejected}


def valid_duplicate(score, by_id: dict, recent_ids: set[int]) -> int | None:
    """Accept duplicate_of only if it points to a real, non-duplicate article."""
    target = score.duplicate_of
    if target is None or target == score.id:
        return None
    if target in recent_ids:
        return target
    if target in by_id and by_id[target].duplicate_of is None:
        return target
    return None
