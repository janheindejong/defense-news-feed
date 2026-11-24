"""Claude client and prompt loading.

Prompts live in config/prompts/*.md and use {{placeholders}}. HTML comments in
the Markdown files are notes for humans and are removed before sending.
"""

import re

import anthropic

from app.db import ROOT, utc_now

CONFIG_DIR = ROOT / "config"
PROMPTS_DIR = CONFIG_DIR / "prompts"

COMMENT = re.compile(r"<!--.*?-->", re.S)
PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def client() -> anthropic.Anthropic:
    # Reads ANTHROPIC_API_KEY from the environment (loaded from .env by the pipeline).
    return anthropic.Anthropic(max_retries=4)


def is_temporary(error: anthropic.APIError) -> bool:
    """Rate limits, overload and network errors: skip this item and retry on a later run.
    Anything else (bad key, bad request) is a configuration problem that should stop the run."""
    if isinstance(error, (anthropic.RateLimitError, anthropic.APIConnectionError)):
        return True
    return isinstance(error, anthropic.APIStatusError) and error.status_code >= 500


def response_text(response) -> str:
    return "".join(block.text for block in response.content if block.type == "text").strip()


def record_usage(conn, stage: str, model: str, usage, *, topic_id: int | None = None,
                 article_id: int | None = None, division: str | None = None) -> None:
    """File one call's tokens in llm_calls, the bill per topic and stage (priced by app/costs.py).

    division: for the editor-in-chief's calls, which serve every topic of a division.

    Call it as soon as a response is in, before checking the answer: a rejected answer
    is billed too. usage None (no response) files nothing.
    """
    if usage is None:
        return
    with conn:
        conn.execute(
            """
            INSERT INTO llm_calls (called_at, stage, topic_id, article_id, division, model, input_tokens,
                                   output_tokens, cache_read_tokens, cache_write_tokens)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (utc_now(), stage, topic_id, article_id, division, model, usage.input_tokens, usage.output_tokens,
             getattr(usage, "cache_read_input_tokens", None) or 0,
             getattr(usage, "cache_creation_input_tokens", None) or 0),
        )


def read_markdown(path) -> str:
    return COMMENT.sub("", path.read_text(encoding="utf-8")).strip()


def render_prompt(name: str, /, **values: str) -> str:
    """Load a shared prompt, config/prompts/<name>.md, and fill in its {{placeholders}}."""
    return render_file(PROMPTS_DIR / f"{name}.md", **values)


def render_file(path, /, **values: str) -> str:
    """Load a Markdown prompt file and fill in its {{placeholders}}."""
    template = read_markdown(path)

    missing = set(PLACEHOLDER.findall(template)) - values.keys()
    if missing:
        try:
            shown = path.relative_to(CONFIG_DIR)
        except ValueError:
            shown = path
        raise ValueError(f"{shown}: no value for {', '.join(sorted(missing))}")

    return PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
