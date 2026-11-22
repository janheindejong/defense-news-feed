"""What the office costs: the tokens filed in llm_calls, priced with config/prices.md.

Prices are in US dollars per million tokens, the API's billing currency. A
topic's cost is its own calls (the intern's first and second look, the
editor's plan and write calls) plus a share of the summaries. One summary
serves every topic, so its cost is split equally over the topics that
selected the article at the first look (the reason the intern summarized it)
or included it by hand. A summary no topic claims is billed to topic None
("unassigned"), so the topics always add up to the whole bill.
"""

import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from app import triage
from app.feeds import table_rows
from app.llm import CONFIG_DIR

PRICES_PATH = CONFIG_DIR / "prices.md"
STAGES = ("triage", "summarize", "rescore", "digest_plan", "digest_write")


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
                       OR (COALESCE(t.triage_score, t.score) >= ? AND t.duplicate_of IS NULL))) AS claimed_by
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
        else:
            result.costs[row["topic_id"]][row["stage"]] += cost
    return result


def _ids(json_array: str | None) -> list[int]:
    return [i for i in json.loads(json_array or "[]") if i is not None]
