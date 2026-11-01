"""Stage 4: a short summary of each extracted article.

The summaries are shown in the front-end. The weekly digest works from the full
text, so a missing summary never blocks the digest.
"""

import logging
import sqlite3

import anthropic

from app import llm

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"


def run(conn: sqlite3.Connection) -> dict:
    system = llm.render_prompt("article_summary")
    client = llm.client()

    rows = conn.execute(
        "SELECT id, title, full_text FROM articles WHERE status = 'extracted' AND summary IS NULL ORDER BY id"
    ).fetchall()
    stats = {"articles": len(rows), "summarized": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0}

    for row in rows:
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
