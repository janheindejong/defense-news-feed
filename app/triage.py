"""Stage 2: score new articles for relevance with Claude.

Articles with status 'new' are sent in batches (title, source, date, RSS
snippet). Each gets a score, a reason and tags; articles scoring at least
SELECT_THRESHOLD become 'selected', the rest 'rejected'. Duplicates of an
already selected story are rejected but keep their score.
"""

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Literal

import anthropic
from pydantic import BaseModel

from app import llm
from app.db import to_iso

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
BATCH_SIZE = 20
SELECT_THRESHOLD = 6
# Already selected articles from this period are shown to the model for duplicate detection.
DUPLICATE_WINDOW_DAYS = 7
SNIPPET_CHARS = 600

TAG_LINE = re.compile(r"^- `([a-z0-9-]+)`:", re.M)


class TriageError(RuntimeError):
    pass


def run(conn: sqlite3.Connection) -> dict:
    today = datetime.now(timezone.utc)
    system = llm.render_prompt("triage", context=llm.load_context(), today=f"{today.day} {today:%B %Y}")
    result_model = build_result_model(parse_tags(system))
    client = llm.client()

    rows = conn.execute(
        """
        SELECT a.id, s.name AS source, a.published_at, a.title, a.rss_summary
        FROM articles a JOIN sources s ON s.id = a.source_id
        WHERE a.status = 'new'
        ORDER BY a.published_at IS NULL, a.published_at, a.id
        """
    ).fetchall()

    stats = {"articles": len(rows), "selected": 0, "rejected": 0, "duplicates": 0,
             "unscored": 0, "batches_failed": 0, "input_tokens": 0, "output_tokens": 0}

    # Oldest first, so the original report of a story is selected before its repeats.
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start:start + BATCH_SIZE]
        recent = recently_selected(conn)
        try:
            scores, usage = score_batch(client, system, result_model, batch, recent)
        except (TriageError, anthropic.RateLimitError, anthropic.APIConnectionError) as e:
            log.warning("batch at %d failed: %s", start, e)
            stats["batches_failed"] += 1
            continue
        except anthropic.APIStatusError as e:
            if e.status_code < 500:
                raise  # bad key, bad request: a configuration problem, stop the run
            log.warning("batch at %d failed: %s", start, e)
            stats["batches_failed"] += 1
            continue

        stats["input_tokens"] += usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        stats["output_tokens"] += usage.output_tokens

        counts = save_scores(conn, batch, scores, {r["id"] for r in recent})
        for key, value in counts.items():
            stats[key] += value
        log.info("batch %d/%d: %s", start // BATCH_SIZE + 1, -(-len(rows) // BATCH_SIZE), counts)

    return stats


def parse_tags(prompt: str) -> list[str]:
    tags = TAG_LINE.findall(prompt)
    if not tags:
        raise ValueError("prompts/triage.md: no tags found under '# Tags'")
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


def recently_selected(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    cutoff = to_iso(datetime.now(timezone.utc) - timedelta(days=DUPLICATE_WINDOW_DAYS))
    return conn.execute(
        """
        SELECT id, title FROM articles
        WHERE status IN ('selected', 'extracted', 'failed') AND COALESCE(published_at, fetched_at) >= ?
        ORDER BY id
        """,
        (cutoff,),
    ).fetchall()


def score_batch(client, system, result_model, batch, recent):
    response = client.messages.parse(
        model=MODEL,
        max_tokens=8000,
        output_config={"effort": "low"},
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": format_request(batch, recent)}],
        output_format=result_model,
    )

    if response.stop_reason == "refusal":
        raise TriageError(f"model refused the batch ({response.stop_details})")
    if response.stop_reason == "max_tokens":
        raise TriageError("response hit max_tokens")
    if response.parsed_output is None:
        raise TriageError("no structured output in response")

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


def save_scores(conn, batch, scores, recent_ids: set[int]) -> dict:
    batch_ids = {r["id"] for r in batch}
    by_id = {s.id: s for s in scores if s.id in batch_ids}
    counts = {"selected": 0, "rejected": 0, "duplicates": 0, "unscored": len(batch_ids - by_id.keys())}

    with conn:
        for article_id, s in by_id.items():
            score = max(0, min(10, s.score))
            duplicate_of = valid_duplicate(s, by_id, recent_ids)
            selected = score >= SELECT_THRESHOLD and duplicate_of is None
            reason = f"Duplicate of #{duplicate_of}. {s.reason}" if duplicate_of else s.reason

            conn.execute(
                """
                UPDATE articles SET status = ?, relevance_score = ?, relevance_reason = ?, tags = ?
                WHERE id = ? AND status = 'new'
                """,
                ("selected" if selected else "rejected", score, reason,
                 json.dumps(sorted(set(s.tags))), article_id),
            )
            counts["selected" if selected else "rejected"] += 1
            counts["duplicates"] += duplicate_of is not None

    # Articles the model skipped stay 'new' and are retried on the next run.
    return counts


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
