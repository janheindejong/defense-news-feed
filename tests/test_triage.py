import json
from types import SimpleNamespace

import pydantic
import pytest

from app import triage
from tests.conftest import add_article

TAGS = ["aerial", "maritime", "tevv"]
Result = triage.build_result_model(TAGS)


def scores(*entries):
    return Result.model_validate({"articles": list(entries)}).articles


def entry(article_id, score, duplicate_of=None, tags=("aerial",)):
    return {"id": article_id, "score": score, "reason": f"reason {article_id}",
            "tags": list(tags), "duplicate_of": duplicate_of}


def test_result_model_rejects_unknown_tags():
    with pytest.raises(pydantic.ValidationError):
        scores(entry(1, 5, tags=["space"]))


def test_save_scores_selects_by_threshold(conn):
    for i in (1, 2):
        add_article(conn, i)
    batch = conn.execute("SELECT id FROM articles").fetchall()

    counts = triage.save_scores(conn, batch, scores(entry(1, 8, tags=["tevv", "aerial", "tevv"]), entry(2, 3)), set())

    assert counts == {"selected": 1, "rejected": 1, "duplicates": 0, "unscored": 0}
    row = conn.execute("SELECT status, relevance_score, tags FROM articles WHERE id = 1").fetchone()
    assert row["status"] == "selected" and row["relevance_score"] == 8
    assert json.loads(row["tags"]) == ["aerial", "tevv"]
    assert conn.execute("SELECT status FROM articles WHERE id = 2").fetchone()[0] == "rejected"


def test_save_scores_rejects_duplicates_but_keeps_score(conn):
    add_article(conn, 1, status="selected")
    add_article(conn, 2)
    batch = conn.execute("SELECT id FROM articles WHERE id = 2").fetchall()

    counts = triage.save_scores(conn, batch, scores(entry(2, 9, duplicate_of=1)), recent_ids={1})

    assert counts["duplicates"] == 1 and counts["selected"] == 0
    row = conn.execute("SELECT status, relevance_score, relevance_reason FROM articles WHERE id = 2").fetchone()
    assert row["status"] == "rejected" and row["relevance_score"] == 9
    assert row["relevance_reason"].startswith("Duplicate of #1.")


def test_save_scores_leaves_skipped_and_ignores_unknown_ids(conn):
    for i in (1, 2):
        add_article(conn, i)
    batch = conn.execute("SELECT id FROM articles").fetchall()

    counts = triage.save_scores(conn, batch, scores(entry(1, 7), entry(99, 10)), set())

    assert counts["unscored"] == 1
    assert conn.execute("SELECT status FROM articles WHERE id = 2").fetchone()[0] == "new"


def test_save_scores_clamps_score(conn):
    add_article(conn, 1)
    batch = conn.execute("SELECT id FROM articles").fetchall()
    triage.save_scores(conn, batch, scores(entry(1, 14)), set())
    assert conn.execute("SELECT relevance_score FROM articles").fetchone()[0] == 10


def ns(article_id, duplicate_of=None):
    return SimpleNamespace(id=article_id, duplicate_of=duplicate_of)


@pytest.mark.parametrize(
    "score, by_id, recent, expected",
    [
        (ns(2, 1), {}, {1}, 1),                         # duplicate of an already selected article
        (ns(2, 3), {3: ns(3)}, set(), 3),               # duplicate of another article in the batch
        (ns(2, 3), {3: ns(3, 2)}, set(), None),         # mutual duplicates: don't drop both
        (ns(2, 2), {}, set(), None),                    # duplicate of itself
        (ns(2, 77), {}, {1}, None),                     # unknown target
        (ns(2), {}, {1}, None),                         # not a duplicate
    ],
)
def test_valid_duplicate(score, by_id, recent, expected):
    assert triage.valid_duplicate(score, by_id, recent) == expected


def test_format_request_lists_recent_and_batch(conn):
    add_article(conn, 5, title="USV trial")
    batch = conn.execute(
        "SELECT a.id, 'Feed' AS source, a.published_at, a.title, a.rss_summary FROM articles a"
    ).fetchall()
    text = triage.format_request(batch, [{"id": 1, "title": "Earlier story"}])
    assert "- [1] Earlier story" in text
    assert '<article id="5">' in text and "title: USV trial" in text
