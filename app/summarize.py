"""Stage 4: a factual summary of each extracted article (4 to 6 sentences).

The weekly digest plans each edition from these summaries and reads the full
text only of the articles it picks as top stories; the front-ends show them
too. An article without a summary (it failed here) still reaches the digest,
with its RSS snippet instead. One summary serves every topic, so the prompt
(config/prompts/article_summary.md) keeps it neutral.
"""

import logging
import sqlite3

import anthropic

from app import llm

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
# Log a progress line every this many articles: one call per article, so a big
# batch (after clearing summaries) would otherwise look stuck.
PROGRESS_EVERY = 10


def run(conn: sqlite3.Connection) -> dict:
    system = llm.render_prompt("article_summary")
    client = llm.client()

    rows = conn.execute(
        "SELECT id, title, full_text FROM articles WHERE status = 'extracted' AND summary IS NULL ORDER BY id"
    ).fetchall()
    stats = {"articles": len(rows), "summarized": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0}
    log.info("%d articles to summarize", len(rows))

    for done, row in enumerate(rows):
        if done and done % PROGRESS_EVERY == 0:
            log.info("%d/%d done (%d failed)", done, len(rows), stats["failed"])
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=2000,
                output_config={"effort": "low"},
                system=system,
                messages=[{"role": "user", "content": f"<article>\ntitle: {row['title']}\n\n{row['full_text']}\n</article>"}],
            )
        except anthropic.APIError as e:
            if not llm.is_temporary(e):
                raise
            log.warning("#%d: %s", row["id"], e)
            stats["failed"] += 1
            continue

        llm.record_usage(conn, "summarize", MODEL, response.usage, article_id=row["id"])
        stats["input_tokens"] += response.usage.input_tokens
        stats["output_tokens"] += response.usage.output_tokens
        summary = llm.response_text(response)
        if response.stop_reason != "end_turn" or not summary:
            log.warning("#%d: no summary (stop_reason %s)", row["id"], response.stop_reason)
            stats["failed"] += 1
            continue

        with conn:
            conn.execute("UPDATE articles SET summary = ? WHERE id = ?", (summary, row["id"]))
        stats["summarized"] += 1

    return stats
