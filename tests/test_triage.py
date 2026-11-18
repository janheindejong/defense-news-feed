import json
from types import SimpleNamespace

import pydantic
import pytest

from app import triage
from tests.conftest import add_article, add_score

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


def verdict(conn, article_id, topic_id=1):
    return conn.execute(
        "SELECT * FROM article_topics WHERE article_id = ? AND topic_id = ?", (article_id, topic_id)
    ).fetchone()


def test_save_scores_selects_by_threshold(conn):
    for i in (1, 2):
        add_article(conn, i)
    batch = conn.execute("SELECT id FROM articles").fetchall()

    counts = triage.save_scores(conn, 1, batch, scores(entry(1, 8, tags=["tevv", "aerial", "tevv"]), entry(2, 3)), set())

    assert counts == {"selected": 1, "rejected": 1, "duplicates": 0, "unscored": 0}
    row = verdict(conn, 1)
    assert row["status"] == "selected" and row["score"] == 8
    assert json.loads(row["tags"]) == ["aerial", "tevv"]
    assert verdict(conn, 2)["status"] == "rejected"
    assert verdict(conn, 1, topic_id=2) is None  # other topic untouched


def test_save_scores_rejects_duplicates_but_keeps_score(conn):
    add_article(conn, 1, status="selected")
    add_article(conn, 2)
    batch = conn.execute("SELECT id FROM articles WHERE id = 2").fetchall()

    counts = triage.save_scores(conn, 1, batch, scores(entry(2, 9, duplicate_of=1)), recent_ids={1})

    assert counts["duplicates"] == 1 and counts["selected"] == 0
    row = verdict(conn, 2)
    assert row["status"] == "rejected" and row["score"] == 9
    assert row["duplicate_of"] == 1 and row["reason"] == "reason 2"


def test_save_scores_leaves_skipped_and_ignores_unknown_ids(conn):
    for i in (1, 2):
        add_article(conn, i)
    batch = conn.execute("SELECT id FROM articles").fetchall()

    counts = triage.save_scores(conn, 1, batch, scores(entry(1, 7), entry(99, 10)), set())

    assert counts["unscored"] == 1
    assert verdict(conn, 2) is None
    assert conn.execute("SELECT count(*) FROM article_topics").fetchone()[0] == 1


def test_save_scores_clamps_score(conn):
    add_article(conn, 1)
    batch = conn.execute("SELECT id FROM articles").fetchall()
    triage.save_scores(conn, 1, batch, scores(entry(1, 14)), set())
    assert verdict(conn, 1)["score"] == 10


def status(conn, article_id):
    return conn.execute("SELECT status FROM articles WHERE id = ?", (article_id,)).fetchone()[0]


def test_article_stays_new_until_every_topic_scored_it(conn):
    add_article(conn, 1)
    add_score(conn, 1, topic_id=1, status="rejected")
    triage.update_article_status(conn)
    assert status(conn, 1) == "new"

    add_score(conn, 1, topic_id=2, status="rejected")
    assert triage.update_article_status(conn) == {"selected": 0, "rejected": 1}
    assert status(conn, 1) == "rejected"


def test_article_selected_when_any_topic_wants_it(conn):
    add_article(conn, 1)
    add_score(conn, 1, topic_id=2, status="selected")
    triage.update_article_status(conn)
    assert status(conn, 1) == "selected"  # before topic 1 scored it: extraction can start


def test_rejected_article_comes_back_for_a_new_topic_or_include(conn):
    add_article(conn, 1, status="rejected")
    add_score(conn, 1, topic_id=1, status="rejected", override="include")
    triage.update_article_status(conn)
    assert status(conn, 1) == "selected"


def test_excluded_article_does_not_count_as_wanted(conn):
    add_article(conn, 1)
    add_score(conn, 1, topic_id=1, status="selected", override="exclude")
    add_score(conn, 1, topic_id=2, status="rejected")
    triage.update_article_status(conn)
    assert status(conn, 1) == "rejected"


def test_extracted_articles_are_never_changed(conn):
    add_article(conn, 1, status="extracted")
    add_score(conn, 1, topic_id=1, status="rejected")
    add_score(conn, 1, topic_id=2, status="rejected")
    triage.update_article_status(conn)
    assert status(conn, 1) == "extracted"


def test_stale_unscored_article_is_rejected(conn):
    add_article(conn, 1)
    conn.execute("UPDATE articles SET fetched_at = '2020-01-01T00:00:00Z'")
    triage.update_article_status(conn)
    assert status(conn, 1) == "rejected"


def test_recently_selected_is_per_topic(conn):
    for i in (1, 2, 3):
        add_article(conn, i)
    add_score(conn, 1, topic_id=1, status="selected")
    add_score(conn, 2, topic_id=2, status="selected")
    add_score(conn, 3, topic_id=1, status="rejected", override="include")
    assert [r["id"] for r in triage.recently_selected(conn, 1)] == [1, 3]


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
