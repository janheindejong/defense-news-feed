"""Topics: one weekly digest each, defined in config/topics.md and config/topics/<slug>/."""

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app import llm
from app.feeds import table_rows

TOPICS_PATH = llm.CONFIG_DIR / "topics.md"
TOPICS_DIR = llm.CONFIG_DIR / "topics"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


@dataclass(frozen=True)
class Topic:
    slug: str
    name: str
    subject: str
    active: bool = True
    id: int | None = None  # set once synced with the database

    @property
    def dir(self) -> Path:
        return TOPICS_DIR / self.slug

    @property
    def feeds_path(self) -> Path:
        return self.dir / "feeds.md"

    def context(self) -> str:
        return llm.read_markdown(self.dir / "context.md")

    def render(self, name: str, /, **values: str) -> str:
        """Fill in one of the topic's prompts (triage, digest); {{context}} is added automatically."""
        return llm.render_file(self.dir / f"{name}.md", **({"context": self.context()} | values))


def load_topics(path: Path = TOPICS_PATH) -> list[Topic]:
    """Read config/topics.md (| Slug | Name | Subject | Active |), active and inactive."""
    topics: list[Topic] = []
    for lineno, (slug, name, subject, active) in table_rows(path, 4):
        where = f"{path.name}:{lineno}"
        if not SLUG.match(slug):
            raise ValueError(f"{where}: slug {slug!r} must be lowercase letters, digits and dashes")
        if any(t.slug == slug for t in topics):
            raise ValueError(f"{where}: duplicate slug {slug}")
        if not name or not subject:
            raise ValueError(f"{where}: needs a name and a subject")
        if active.lower() not in ("yes", "no"):
            raise ValueError(f"{where}: Active must be 'yes' or 'no'")
        topic = Topic(slug, name, subject, active.lower() == "yes")
        if topic.active:
            for file in ("context.md", "triage.md", "digest.md"):
                if not (topic.dir / file).exists():
                    raise ValueError(f"{where}: missing config/topics/{slug}/{file}")
        topics.append(topic)

    if not any(t.active for t in topics):
        raise ValueError(f"{path.name}: no active topics")
    return topics


def sync_topics(conn: sqlite3.Connection, topics: list[Topic]) -> None:
    """Make the topics table match topics.md. Topics are never deleted, only deactivated."""
    with conn:
        for topic in topics:
            conn.execute(
                """
                INSERT INTO topics (slug, name, subject, active) VALUES (?, ?, ?, ?)
                ON CONFLICT (slug) DO UPDATE SET name = excluded.name, subject = excluded.subject,
                                                 active = excluded.active
                """,
                (topic.slug, topic.name, topic.subject, int(topic.active)),
            )
        slugs = [t.slug for t in topics]
        conn.execute(f"UPDATE topics SET active = 0 WHERE slug NOT IN ({','.join('?' * len(slugs))})", slugs)


def active_topics(conn: sqlite3.Connection, only: str | None = None) -> list[Topic]:
    """Sync from config and return the active topics with their database ids.

    only: a slug, to restrict to one topic (an error if it is unknown or inactive).
    """
    sync_topics(conn, load_topics())
    rows = conn.execute("SELECT id, slug, name, subject FROM topics WHERE active = 1 ORDER BY id").fetchall()
    topics = [Topic(r["slug"], r["name"], r["subject"], True, r["id"]) for r in rows]
    if only is not None:
        topics = [t for t in topics if t.slug == only]
        if not topics:
            raise ValueError(f"unknown or inactive topic {only!r}; see config/topics.md")
    return topics
