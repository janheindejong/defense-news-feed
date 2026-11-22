"""Topics: one weekly digest each, defined in config/topics.md and config/topics/<slug>/.

Divisions (config/divisions.md) are the TNO DSS divisions; a topic belongs to
one of them or to none. The front-ends group the topics per division.

Configuration has three layers, from general to specific:
1. shared (config/): TNO Defence, Safety & Security as a whole;
2. division (config/divisions/<slug>/, optional, also when the topic has a
   division): the DSS division whose business developers read the topic;
3. topic (config/topics/<slug>/): the topic's own focus.

- context: the context.md of every layer, general first (the division's is optional).
- triage, rescore and digest prompts, the scoring rules that triage and
  rescore share (scoring.md, filled in at {{scoring}}) and the tag list
  (tags.md, filled in at {{tags}}): the most specific <name>.md: the topic's
  own, else the division's, else the shared config/prompts/<name>.md.
- feeds: config/feeds.md plus the feeds.md of each division and topic in use.
"""

import re
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from app import llm
from app.feeds import table_rows

TOPICS_PATH = llm.CONFIG_DIR / "topics.md"
TOPICS_DIR = llm.CONFIG_DIR / "topics"
DIVISIONS_PATH = llm.CONFIG_DIR / "divisions.md"
DIVISIONS_DIR = llm.CONFIG_DIR / "divisions"
SHARED_CONTEXT = llm.CONFIG_DIR / "context.md"
PROMPTS = ("triage", "rescore", "scoring", "digest", "tags")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


@dataclass(frozen=True)
class Division:
    slug: str
    name: str


@dataclass(frozen=True)
class Topic:
    slug: str
    name: str
    subject: str
    active: bool = True
    id: int | None = None  # set once synced with the database
    division: str = ""  # slug from config/divisions.md, or "" for a topic for all of DSS
    replaces: tuple[str, ...] = ()  # slugs of the inactive topics whose readers moved to this one

    @property
    def dir(self) -> Path:
        return TOPICS_DIR / self.slug

    @property
    def division_dir(self) -> Path | None:
        """The division's config directory, if the topic has a division and the directory exists."""
        path = DIVISIONS_DIR / self.division if self.division else None
        return path if path is not None and path.is_dir() else None

    def layers(self) -> list[Path]:
        """The division's (if any) and the topic's directories, general first."""
        return [d for d in (self.division_dir, self.dir) if d is not None]

    @property
    def feeds_path(self) -> Path:
        return self.dir / "feeds.md"

    def context(self) -> str:
        """The shared context, then the division's (if any), then this topic's focus."""
        paths = [SHARED_CONTEXT] + [d / "context.md" for d in self.layers()]
        return "\n\n".join(llm.read_markdown(p) for p in paths if p.exists())

    def prompt_path(self, name: str) -> Path:
        """The most specific triage.md / digest.md / tags.md: the topic's, the division's or the shared one."""
        for d in reversed(self.layers()):
            if (d / f"{name}.md").exists():
                return d / f"{name}.md"
        return llm.PROMPTS_DIR / f"{name}.md"

    def render(self, name: str, /, **values: str) -> str:
        """Fill in one of the topic's prompts (triage, rescore, digest).

        {{context}}, {{topic}} (the topic's name), {{tags}} (its tags.md) and
        {{scoring}} (its scoring.md, itself filled in) are filled in automatically.
        """
        tags = llm.read_markdown(self.prompt_path("tags"))
        filled = {"context": self.context(), "topic": self.name, "tags": tags} | values
        if name != "scoring":
            filled.setdefault("scoring", llm.render_file(self.prompt_path("scoring"), **filled))
        return llm.render_file(self.prompt_path(name), **filled)


def load_divisions(path: Path | None = None) -> list[Division]:
    """Read config/divisions.md (| Slug | Name |), in table order."""
    path = path or DIVISIONS_PATH
    divisions: list[Division] = []
    for lineno, (slug, name) in table_rows(path, 2):
        where = f"{path.name}:{lineno}"
        if not SLUG.match(slug):
            raise ValueError(f"{where}: slug {slug!r} must be lowercase letters, digits and dashes")
        if any(d.slug == slug for d in divisions):
            raise ValueError(f"{where}: duplicate slug {slug}")
        if not name:
            raise ValueError(f"{where}: needs a name")
        divisions.append(Division(slug, name))
    return divisions


def load_topics(path: Path = TOPICS_PATH, divisions: list[Division] | None = None) -> list[Topic]:
    """Read config/topics.md (| Slug | Name | Subject | Division | Active | Replaces |), active and inactive.

    divisions: the known divisions (default: config/divisions.md).
    Replaces: comma-separated slugs of inactive topics in the same file, or empty.
    """
    known = {d.slug for d in (load_divisions() if divisions is None else divisions)}
    topics: list[Topic] = []
    replaced: dict[str, tuple[str, list[str]]] = {}
    for lineno, (slug, name, subject, division, active, replaces) in table_rows(path, 6):
        where = f"{path.name}:{lineno}"
        if not SLUG.match(slug):
            raise ValueError(f"{where}: slug {slug!r} must be lowercase letters, digits and dashes")
        if any(t.slug == slug for t in topics):
            raise ValueError(f"{where}: duplicate slug {slug}")
        if not name or not subject:
            raise ValueError(f"{where}: needs a name and a subject")
        if active.lower() not in ("yes", "no"):
            raise ValueError(f"{where}: Active must be 'yes' or 'no'")
        if division and division not in known:
            raise ValueError(f"{where}: division {division!r} is not in divisions.md")
        predecessors = [s.strip() for s in replaces.split(",") if s.strip()]
        replaced[slug] = (where, predecessors)
        topic = Topic(slug, name, subject, active.lower() == "yes", division=division,
                      replaces=tuple(predecessors))
        if topic.active:
            if not (topic.dir / "context.md").exists():
                raise ValueError(f"{where}: missing config/topics/{slug}/context.md")
            for name in PROMPTS:
                if not topic.prompt_path(name).exists():
                    raise ValueError(f"{where}: no {name}.md for this topic or in config/prompts/")
        topics.append(topic)

    if not any(t.active for t in topics):
        raise ValueError(f"{path.name}: no active topics")

    # A topic may only build on topics nobody reads any more: active topics stay independent.
    inactive = {t.slug for t in topics if not t.active}
    for slug, (where, predecessors) in replaced.items():
        for predecessor in predecessors:
            if predecessor not in inactive:
                raise ValueError(f"{where}: Replaces {predecessor!r} must be an inactive topic in this file")
    return topics


def sync_topics(conn: sqlite3.Connection, topics: list[Topic], divisions: list[Division] | None = None) -> None:
    """Make the divisions and topics tables match divisions.md and topics.md.

    Neither is ever deleted: topics are deactivated, divisions only keep their last name and order.
    """
    divisions = load_divisions() if divisions is None else divisions
    with conn:
        for position, division in enumerate(divisions, start=1):
            conn.execute(
                """
                INSERT INTO divisions (slug, name, position) VALUES (?, ?, ?)
                ON CONFLICT (slug) DO UPDATE SET name = excluded.name, position = excluded.position
                """,
                (division.slug, division.name, position),
            )
        for topic in topics:
            conn.execute(
                """
                INSERT INTO topics (slug, name, subject, active, division) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (slug) DO UPDATE SET name = excluded.name, subject = excluded.subject,
                                                 active = excluded.active, division = excluded.division
                """,
                (topic.slug, topic.name, topic.subject, int(topic.active), topic.division or None),
            )
        slugs = [t.slug for t in topics]
        conn.execute(f"UPDATE topics SET active = 0 WHERE slug NOT IN ({','.join('?' * len(slugs))})", slugs)


def active_topics(conn: sqlite3.Connection, only: str | None = None) -> list[Topic]:
    """Sync from config and return the active topics with their database ids.

    only: a slug, to restrict to one topic (an error if it is unknown or inactive).
    """
    configured = {t.slug: t for t in load_topics()}
    sync_topics(conn, list(configured.values()))
    rows = conn.execute("SELECT id, slug FROM topics WHERE active = 1 ORDER BY id").fetchall()
    topics = [replace(configured[r["slug"]], id=r["id"]) for r in rows]
    if only is not None:
        topics = [t for t in topics if t.slug == only]
        if not topics:
            raise ValueError(f"unknown or inactive topic {only!r}; see config/topics.md")
    return topics


def configured_topic(slug: str) -> Topic:
    """The topic as configured in topics.md (with its division), or a bare one if it is not listed."""
    try:
        found = [t for t in load_topics() if t.slug == slug]
    except (OSError, ValueError):
        found = []
    return found[0] if found else Topic(slug, slug, slug, False)
