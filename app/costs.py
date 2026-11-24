"""What the office costs: the tokens filed in llm_calls, priced with config/prices.md.

Prices are in US dollars per million tokens, the API's billing currency. A
topic's cost is its own calls (the intern's first and second look, the
editor's plan and write calls) plus a share of the summaries. One summary
serves every topic, so its cost is split equally over the topics that
selected the article at the first look (the reason the intern summarized it)
or included it by hand. A summary no topic claims is billed to topic None
("unassigned"), so the topics always add up to the whole bill. The
editor-in-chief's calls serve a whole division: their cost is split equally
over the division's active topics.
"""

import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from app import triage
from app.db import to_iso
from app.feeds import table_rows
from app.llm import CONFIG_DIR

PRICES_PATH = CONFIG_DIR / "prices.md"


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens."""
    input: float
    output: float
    cache_read: float
    cache_write: float

    def of(self, call) -> float:
        """The dollar cost of one llm_calls row."""
        return (call["input_tokens"] * self.input + call["output_tokens"] * self.output
                + call["cache_read_tokens"] * self.cache_read
                + call["cache_write_tokens"] * self.cache_write) / 1_000_000


def load_prices(path: Path = PRICES_PATH) -> dict[str, Price]:
    """Read prices.md (| Model | Input | Output | Cache read | Cache write |)."""
    prices: dict[str, Price] = {}
    for lineno, (model, *numbers) in table_rows(path, 5):
        try:
            prices[model] = Price(*(float(n) for n in numbers))
        except ValueError:
            raise ValueError(f"{path.name}:{lineno}: prices must be numbers") from None
    return prices


@dataclass
class Bill:
    """Dollars per topic (None = unassigned summaries) and stage, over a period."""
    costs: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(float)))
    calls: int = 0
    unpriced_calls: int = 0  # by a model missing from prices.md: their cost is unknown, not zero

    def topic(self, topic_id: int | None) -> float:
        return sum(self.costs.get(topic_id, {}).values())

    def stage(self, stage: str) -> float:
        return sum(by_stage.get(stage, 0.0) for by_stage in self.costs.values())

    def office_roles(self) -> dict[str, float]:
        """{"intern": dollars, "editor": dollars} over all topics."""
        stages: dict[str, float] = defaultdict(float)
        for by_stage in self.costs.values():
            for stage, amount in by_stage.items():
                stages[stage] += amount
        return by_office_role(stages)

    @property
    def total(self) -> float:
        return sum(self.topic(t) for t in self.costs)


def bill(conn: sqlite3.Connection, start: str, end: str, prices: dict[str, Price] | None = None) -> Bill:
    """The cost of every call filed from start up to (not including) end, ISO-8601 UTC."""
    prices = load_prices() if prices is None else prices
    rows = conn.execute(
        """
        SELECT c.*,
               (SELECT json_group_array(t.topic_id) FROM article_topics t
                WHERE c.stage = 'summarize' AND t.article_id = c.article_id
                  AND (t.override = 'include'
                       OR (COALESCE(t.triage_score, t.score) >= ? AND t.duplicate_of IS NULL))) AS claimed_by,
               (SELECT json_group_array(tp.id) FROM topics tp
                WHERE c.division IS NOT NULL AND tp.division = c.division AND tp.active = 1) AS division_topics
        FROM llm_calls c
        WHERE c.called_at >= ? AND c.called_at < ?
        """,
        (triage.SELECT_THRESHOLD, start, end),
    ).fetchall()

    result = Bill()
    for row in rows:
        result.calls += 1
        price = prices.get(row["model"])
        if price is None:
            result.unpriced_calls += 1
            continue
        cost = price.of(row)
        if row["stage"] == "summarize":
            claimed = sorted(set(_ids(row["claimed_by"]))) or [None]
            for topic_id in claimed:
                result.costs[topic_id]["summarize"] += cost / len(claimed)
        elif row["division"] and row["topic_id"] is None:
            shared = sorted(set(_ids(row["division_topics"]))) or [None]
            for topic_id in shared:
                result.costs[topic_id][row["stage"]] += cost / len(shared)
        else:
            result.costs[row["topic_id"]][row["stage"]] += cost
    return result


def _ids(json_array: str | None) -> list[int]:
    return [i for i in json.loads(json_array or "[]") if i is not None]


# The office's roles (ARCHITECTURE.md), as the topic page shows where a topic's money goes.
ROLES = {"triage": "Intern, first look", "summarize": "Intern, summaries (share)",
         "rescore": "Intern, second look", "digest_plan": "Editor", "digest_write": "Editor",
         "chief_plan": "Editor-in-chief (share)", "chief_final": "Editor-in-chief (share)"}
OFFICE_ROLES = ("intern", "editor", "chief")


def by_role(costs_by_stage: dict) -> dict[str, float]:
    """{role: dollars}, in the order of ROLES."""
    result: dict[str, float] = {}
    for stage, role in ROLES.items():
        result[role] = result.get(role, 0.0) + costs_by_stage.get(stage, 0.0)
    return result


def office_role(stage: str) -> str:
    """"intern" (Haiku: triage, summaries, rescore), "editor" (Sonnet: the digest's plan and write calls)
    or "chief" (Opus: the editor-in-chief's plan review and final check)."""
    role = ROLES.get(stage, "")
    return "chief" if role.startswith("Editor-in-chief") else "editor" if role.startswith("Editor") else "intern"


def by_office_role(costs_by_stage: dict) -> dict[str, float]:
    """{"intern": dollars, "editor": dollars, "chief": dollars}."""
    result = dict.fromkeys(OFFICE_ROLES, 0.0)
    for stage, amount in costs_by_stage.items():
        result[office_role(stage)] += amount
    return result


def per_week_by_role(conn: sqlite3.Connection, since: str | None,
                     prices: dict[str, Price] | None = None) -> dict[str, dict[str, float]]:
    """{Monday of the week (YYYY-MM-DD): {"intern": dollars, "editor": dollars, "chief": dollars}}, all topics.

    Calls by unpriced models count as 0 here.
    """
    prices = load_prices() if prices is None else prices
    rows = conn.execute(
        """
        SELECT date(called_at, '-6 days', 'weekday 1') AS week, stage, model, sum(input_tokens) AS input_tokens,
               sum(output_tokens) AS output_tokens, sum(cache_read_tokens) AS cache_read_tokens,
               sum(cache_write_tokens) AS cache_write_tokens
        FROM llm_calls WHERE :since IS NULL OR called_at >= :since GROUP BY week, stage, model
        """,
        {"since": since},
    )
    weeks: dict[str, dict[str, float]] = defaultdict(lambda: dict.fromkeys(OFFICE_ROLES, 0.0))
    for row in rows:
        price = prices.get(row["model"])
        weeks[row["week"]][office_role(row["stage"])] += price.of(row) if price else 0.0
    return dict(weeks)


def per_week(conn: sqlite3.Connection, since: str | None, prices: dict[str, Price] | None = None) -> dict[str, float]:
    """{Monday of the week (YYYY-MM-DD): dollars}, all topics. Calls by unpriced models count as 0 here."""
    return {week: sum(roles.values()) for week, roles in per_week_by_role(conn, since, prices).items()}


def sent_editions(conn: sqlite3.Connection, topic_id: int, prices: dict[str, Price] | None = None) -> list[dict]:
    """The topic's editions that reached someone, newest first, each with its cost.

    An edition's cost is the topic's share of everything filed after the previous
    edition was written, up to and including its own writing (the first edition:
    the week before it).
    """
    prices = load_prices() if prices is None else prices
    rows = conn.execute(
        """
        SELECT d.id, d.created_at, d.period_end, d.sent_at,
               (SELECT count(*) FROM sends s WHERE s.digest_id = d.id AND s.status = 'sent') AS recipients
        FROM digests d
        WHERE d.topic_id = ?
          AND d.sent_at IS NOT NULL
        ORDER BY d.created_at, d.id
        """,
        (topic_id,),
    ).fetchall()
    editions, start = [], None
    for row in rows:
        created = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        end = to_iso(created + timedelta(seconds=1))  # the write call is filed just before the digest
        start = start or to_iso(created - timedelta(days=7))
        edition = dict(row)
        edition["cost"] = bill(conn, start, end, prices).topic(topic_id)
        edition["week"] = datetime.fromisoformat(row["period_end"].replace("Z", "+00:00")).isocalendar().week
        editions.append(edition)
        start = end
    return editions[::-1]
