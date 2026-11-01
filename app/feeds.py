"""Parse config/feeds.md into a list of feeds."""

from dataclasses import dataclass
from pathlib import Path

from app.db import ROOT

FEEDS_PATH = ROOT / "config" / "feeds.md"


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    notes: str


def load_feeds(path: Path = FEEDS_PATH) -> list[Feed]:
    """Read the Markdown table (| Name | URL | Notes |) and return its rows."""
    feeds: list[Feed] = []
    seen: set[str] = set()

    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line.startswith("|"):
            continue

        cells = [c.strip() for c in line.strip("|").split("|")]
        # Header row and the |----|----| separator row.
        if cells[0].lower() == "name" or set("".join(cells)) <= set("-: "):
            continue
        if len(cells) != 3:
            raise ValueError(f"{path.name}:{lineno}: expected 3 columns, got {len(cells)}")

        name, url, notes = cells
        if not name or not url.startswith(("http://", "https://")):
            raise ValueError(f"{path.name}:{lineno}: needs a name and an http(s) URL")
        if url in seen:
            raise ValueError(f"{path.name}:{lineno}: duplicate URL {url}")

        seen.add(url)
        feeds.append(Feed(name, url, notes))

    if not feeds:
        raise ValueError(f"{path.name}: no feeds found")
    return feeds
