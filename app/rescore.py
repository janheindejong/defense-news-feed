"""Stage: the intern's second look. Score summarized articles again, once per topic.

Triage judges an article from its title and RSS snippet. Once an article is
downloaded and summarized (because at least one topic selected it), every
active topic judges it again from the summary, also the topics that rejected
it. The new score, reason and tags replace the first look's in article_topics
(which keeps the first look in triage_score, triage_reason and triage_tags),
and the topic's status follows the new score: an article can be dropped by a
topic that selected it, or picked up by one that rejected it. Each pair is
rescored once.

A duplicate (duplicate_of, from triage) stays rejected whatever its new score.
A manual override still wins over the status. The shared articles.status is
not touched: a summarized article is already 'extracted'.
"""

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Literal

import anthropic
from pydantic import BaseModel

from app import llm, topics, triage
from app.db import to_iso, utc_now
from app.topics import Topic

log = logging.getLogger(__name__)


def run(conn: sqlite3.Connection, topic: str | None = None) -> dict:
    client = llm.client()
    return {t.slug: rescore_topic(conn, client, t) for t in topics.active_topics(conn, only=topic)}


def rescore_topic(conn: sqlite3.Connection, client, topic: Topic) -> dict:
    today = datetime.now(timezone.utc)
    system = topic.render("rescore", today=f"{today.day} {today:%B %Y}")
    result_model = build_result_model(triage.parse_tags(system))

    rows = pending(conn, topic.id, today)
    stats = {"articles": len(rows), "rescored": 0, "selected": 0, "rejected": 0, "picked_up": 0,
             "dropped": 0, "unscored": 0, "batches_failed": 0, "input_tokens": 0, "output_tokens": 0}

    for start in range(0, len(rows), triage.BATCH_SIZE):
        batch = rows[start:start + triage.BATCH_SIZE]
        try:
            scores, usage = triage.ask(client, system, result_model, format_request(batch))
        except triage.TriageError as e:
            llm.record_usage(conn, "rescore", triage.MODEL, e.usage, topic_id=topic.id)
            log.warning("%s: batch at %d failed: %s", topic.slug, start, e)
            stats["batches_failed"] += 1
            continue
        except anthropic.APIError as e:
            if not llm.is_temporary(e):
                raise  # bad key, bad request: a configuration problem, stop the run
            log.warning("%s: batch at %d failed: %s", topic.slug, start, e)
            stats["batches_failed"] += 1
            continue

        llm.record_usage(conn, "rescore", triage.MODEL, usage, topic_id=topic.id)
        stats["input_tokens"] += usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        stats["output_tokens"] += usage.output_tokens

        counts = save_rescores(conn, topic.id, batch, scores)
        for key, value in counts.items():
            stats[key] += value
        log.info("%s: batch %d/%d: %s", topic.slug, start // triage.BATCH_SIZE + 1,
                 -(-len(rows) // triage.BATCH_SIZE), counts)

    return stats


def pending(conn: sqlite3.Connection, topic_id: int, now: datetime) -> list[sqlite3.Row]:
    """The topic's scored articles that have a summary and weren't rescored yet."""
    cutoff = to_iso(now - timedelta(days=triage.SCORE_WINDOW_DAYS))
    return conn.execute(
        """
        SELECT a.id, s.name AS source, a.published_at, a.title, a.summary, t.status, t.duplicate_of
        FROM article_topics t
        JOIN articles a ON a.id = t.article_id
        JOIN sources s ON s.id = a.source_id
        WHERE t.topic_id = ? AND t.rescored_at IS NULL AND a.summary IS NOT NULL AND a.fetched_at >= ?
        ORDER BY a.id
        """,
        (topic_id, cutoff),
    ).fetchall()


def build_result_model(tags: list[str]) -> type[BaseModel]:
    """Like triage's schema, without duplicate_of: duplicates are triage's call."""
    Tag = Literal[tuple(tags)]

    class ArticleScore(BaseModel):
        id: int
        score: int
        reason: str
        tags: list[Tag]

    class RescoreResult(BaseModel):
        articles: list[ArticleScore]

    return RescoreResult


def format_request(batch) -> str:
    parts = [f"# Articles to score ({len(batch)})\n"]
    for row in batch:
        parts.append(
            f'<article id="{row["id"]}">\n'
            f"source: {row['source']}\n"
            f"published: {row['published_at'] or 'unknown'}\n"
            f"title: {row['title']}\n"
            f"summary:\n{row['summary']}\n"
            f"</article>"
        )
    return "\n".join(parts)


def save_rescores(conn, topic_id: int, batch, scores) -> dict:
    """Replace the first look with the second, keeping the first in the triage_* columns."""
    by_row = {r["id"]: r for r in batch}
    by_id = {s.id: s for s in scores if s.id in by_row}
    counts = {"rescored": 0, "selected": 0, "rejected": 0, "picked_up": 0, "dropped": 0,
              "unscored": len(by_row.keys() - by_id.keys())}
    now = utc_now()

    with conn:
        for article_id, s in by_id.items():
            row = by_row[article_id]
            score = max(0, min(10, s.score))
            status = "selected" if score >= triage.SELECT_THRESHOLD and row["duplicate_of"] is None else "rejected"
            # SQLite evaluates the right-hand sides on the old row, so triage_* get the first look.
            conn.execute(
                """
                UPDATE article_topics
                SET triage_score = score, triage_reason = reason, triage_tags = tags,
                    score = ?, reason = ?, tags = ?, status = ?, rescored_at = ?
                WHERE article_id = ? AND topic_id = ? AND rescored_at IS NULL
                """,
                (score, s.reason, json.dumps(sorted(set(s.tags))), status, now, article_id, topic_id),
            )
            counts["rescored"] += 1
            counts[status] += 1
            if status != row["status"]:
                counts["picked_up" if status == "selected" else "dropped"] += 1

    # Articles the model skipped stay unrescored and are retried on the next run.
    return counts
