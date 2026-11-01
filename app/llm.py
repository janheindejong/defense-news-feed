"""Claude client and prompt loading.

Prompts live in config/prompts/*.md and use {{placeholders}}. HTML comments in
the Markdown files are notes for humans and are removed before sending.
"""

import re

import anthropic

from app.db import ROOT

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


def read_markdown(path) -> str:
    return COMMENT.sub("", path.read_text(encoding="utf-8")).strip()


def load_context() -> str:
    return read_markdown(CONFIG_DIR / "context.md")


def render_prompt(name: str, /, **values: str) -> str:
    """Load config/prompts/<name>.md and fill in its {{placeholders}}."""
    template = read_markdown(PROMPTS_DIR / f"{name}.md")

    missing = set(PLACEHOLDER.findall(template)) - values.keys()
    if missing:
        raise ValueError(f"prompts/{name}.md: no value for {', '.join(sorted(missing))}")

    return PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
