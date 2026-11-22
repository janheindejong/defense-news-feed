"""Parse the Markdown tables in config/: feeds.md and each division's and topic's feeds.md."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.db import ROOT

if TYPE_CHECKING:
    from app.topics import Topic

FEEDS_PATH = ROOT / "config" / "feeds.md"


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    topic: str | None = None  # slug of the topic whose feeds.md lists it; None = shared pool


def table_rows(path: Path, columns: int) -> list[tuple[int, list[str]]]:
    """Data rows of every Markdown table in the file, as (line number, cells).

    Header rows (any row directly followed by a |---| separator row) and the
    separator rows themselves are skipped.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    rows: list[tuple[int, list[str]]] = []

    def cells_of(line: str) -> list[str]:
        return [c.strip() for c in line.strip().strip("|").split("|")]

    def is_separator(line: str) -> bool:
        return line.strip().startswith("|") and set("".join(cells_of(line))) <= set("-: ")

    for index, line in enumerate(lines):
        if not line.strip().startswith("|") or is_separator(line):
            continue
        if index + 1 < len(lines) and is_separator(lines[index + 1]):
            continue  # header row
        cells = cells_of(line)
        if len(cells) != columns:
            raise ValueError(f"{path}:{index + 1}: expected {columns} columns, got {len(cells)}")
        rows.append((index + 1, cells))
    return rows


def load_feeds(path: Path = FEEDS_PATH, topic: str | None = None, required: bool = True) -> list[Feed]:
    """Read one feeds table (| Name | URL | Notes |) and return its rows."""
    feeds: list[Feed] = []
    seen: set[str] = set()

    for lineno, (name, url, _notes) in table_rows(path, 3):  # the notes are for humans
        if not name or not url.startswith(("http://", "https://")):
            raise ValueError(f"{path.name}:{lineno}: needs a name and an http(s) URL")
        if url in seen:
            raise ValueError(f"{path.name}:{lineno}: duplicate URL {url}")
        seen.add(url)
        feeds.append(Feed(name, url, topic))

    if required and not feeds:
        raise ValueError(f"{path.name}: no feeds found")
    return feeds


def load_all_feeds(topics: list[Topic], shared_path: Path = FEEDS_PATH) -> list[Feed]:
    """The shared pool plus the extra feeds of each topic's division and of each topic.

    All of them join one pool that every topic scores. A URL may appear only once overall.
    """
    files: list[tuple[str, list[Feed]]] = [("feeds.md", load_feeds(shared_path))]
    divisions = sorted({t.division for t in topics if t.division})
    for division in divisions:
        path = shared_path.parent / "divisions" / division / "feeds.md"
        if path.exists():
            files.append((f"divisions/{division}/feeds.md", load_feeds(path, required=False)))
    for topic in topics:
        if topic.feeds_path.exists():
            files.append((f"topics/{topic.slug}/feeds.md", load_feeds(topic.feeds_path, topic=topic.slug, required=False)))

    seen: dict[str, str] = {}
    feeds: list[Feed] = []
    for where, rows in files:
        for feed in rows:
            if feed.url in seen:
                raise ValueError(f"feed URL {feed.url} is in both {seen[feed.url]} and {where}")
            seen[feed.url] = where
            feeds.append(feed)
    return feeds
