import json
from datetime import datetime, timezone
from types import SimpleNamespace

from app import rescore, triage
from app.db import utc_now
from tests.conftest import add_article, add_score

TAGS = ["aerial", "maritime", "tevv"]
Result = rescore.build_result_model(TAGS)


def scores(*entries):
    return Result.model_validate({"articles": list(entries)}).articles


def entry(article_id, score, tags=("maritime",)):
    return {"id": article_id, "score": score, "reason": f"second look {article_id}", "tags": list(tags)}


def summarized(conn, article_id, **kwargs):
    add_article(conn, article_id, status="extracted", full_text="text", **kwargs)
    conn.execute("UPDATE articles SET summary = ?, fetched_at = ? WHERE id = ?",
                 (f"Summary {article_id}.", utc_now(), article_id))
    conn.commit()


def verdict(conn, article_id, topic_id=1):
    return conn.execute(
        "SELECT * FROM article_topics WHERE article_id = ? AND topic_id = ?", (article_id, topic_id)
    ).fetchone()


def batch(conn, topic_id=1):
    return rescore.pending(conn, topic_id, datetime.now(timezone.utc))


def test_pending_takes_every_summarized_article_once_whatever_the_first_score(conn):
    for i in (1, 2, 3):
        summarized(conn, i)
    add_score(conn, 1, score=9, status="selected")
    add_score(conn, 2, score=0, status="rejected")  # low first scores are rescored too
    add_score(conn, 3, score=5, status="rejected")
    conn.execute("UPDATE article_topics SET rescored_at = ? WHERE article_id = 3", (utc_now(),))
    add_article(conn, 4, status="selected")  # not summarized yet
    add_score(conn, 4)

    assert [r["id"] for r in batch(conn)] == [1, 2]
    assert batch(conn, topic_id=2) == []  # topic 2 hasn't scored them


def test_pending_skips_articles_outside_the_score_window(conn):
    summarized(conn, 1)
    conn.execute("UPDATE articles SET fetched_at = '2020-01-01T00:00:00Z' WHERE id = 1")
    add_score(conn, 1)
    assert batch(conn) == []


def test_save_rescores_keeps_the_first_look_and_follows_the_new_score(conn):
    for i in (1, 2, 3):
        summarized(conn, i)
    add_score(conn, 1, score=8, status="selected", tags=("aerial",))
    add_score(conn, 2, score=4, status="rejected")
    add_score(conn, 3, score=7, status="selected")

    counts = rescore.save_rescores(conn, 1, batch(conn),
                                   scores(entry(1, 3), entry(2, 7, tags=["tevv", "aerial", "tevv"]), entry(3, 7)))

    assert counts == {"rescored": 3, "selected": 2, "rejected": 1, "picked_up": 1, "dropped": 1, "unscored": 0}
    first = verdict(conn, 1)
    assert (first["score"], first["status"], first["reason"]) == (3, "rejected", "second look 1")
    assert (first["triage_score"], first["triage_reason"]) == (8, "reason 1")
    assert json.loads(first["triage_tags"]) == ["aerial"] and json.loads(first["tags"]) == ["maritime"]
    assert first["rescored_at"]
    second = verdict(conn, 2)
    assert (second["status"], second["triage_score"]) == ("selected", 4)
    assert json.loads(second["tags"]) == ["aerial", "tevv"]


def test_duplicate_stays_rejected_and_override_is_kept(conn):
    for i in (1, 2):
        summarized(conn, i)
    add_score(conn, 1, status="selected")
    add_score(conn, 2, score=8, status="rejected", override="include")
    conn.execute("UPDATE article_topics SET duplicate_of = 1 WHERE article_id = 2")

    rescore.save_rescores(conn, 1, batch(conn), scores(entry(2, 9)))

    row = verdict(conn, 2)
    assert (row["score"], row["status"], row["override"]) == (9, "rejected", "include")


def test_skipped_and_unknown_ids_are_left_for_the_next_run(conn):
    for i in (1, 2):
        summarized(conn, i)
        add_score(conn, i)

    counts = rescore.save_rescores(conn, 1, batch(conn), scores(entry(1, 12), entry(99, 10)))

    assert counts["unscored"] == 1 and counts["rescored"] == 1
    assert verdict(conn, 1)["score"] == 10  # clamped
    assert verdict(conn, 2)["rescored_at"] is None
    assert [r["id"] for r in batch(conn)] == [2]


def test_a_pair_is_rescored_only_once(conn):
    summarized(conn, 1)
    add_score(conn, 1, score=8)
    rows = batch(conn)
    rescore.save_rescores(conn, 1, rows, scores(entry(1, 3)))
    rescore.save_rescores(conn, 1, rows, scores(entry(1, 9)))  # stale batch: ignored
    row = verdict(conn, 1)
    assert (row["score"], row["triage_score"]) == (3, 8)


def test_format_request_shows_the_summary_not_the_first_score(conn):
    summarized(conn, 1, title="Navy orders drones")
    add_score(conn, 1, score=8)
    text = rescore.format_request(batch(conn))
    assert '<article id="1">' in text and "title: Navy orders drones" in text
    assert "summary:\nSummary 1." in text
    assert "reason 1" not in text and "score" not in text.split("\n", 1)[1]


def test_rescore_topic_with_a_fake_model(conn, monkeypatch):
    for i in (1, 2):
        summarized(conn, i)
    add_score(conn, 1, score=8)
    add_score(conn, 2, score=2, status="rejected")
    usage = SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    calls = []

    def fake_ask(client, system, result_model, request):
        calls.append(request)
        return result_model.model_validate({"articles": [entry(1, 4), entry(2, 6)]}).articles, usage

    monkeypatch.setattr(triage, "ask", fake_ask)
    topic = SimpleNamespace(id=1, slug="autonomous-systems",
                            render=lambda name, **v: "- `aerial`: x\n- `maritime`: y\n- `tevv`: z")

    stats = rescore.rescore_topic(conn, None, topic)

    assert len(calls) == 1
    assert stats["rescored"] == 2 and stats["picked_up"] == 1 and stats["dropped"] == 1
    assert stats["input_tokens"] == 100
    assert verdict(conn, 2)["status"] == "selected"


def test_rescore_topic_skips_a_failed_batch(conn, monkeypatch):
    summarized(conn, 1)
    add_score(conn, 1)

    def failing(*args):
        raise triage.TriageError("response hit max_tokens")

    monkeypatch.setattr(triage, "ask", failing)
    topic = SimpleNamespace(id=1, slug="t", render=lambda name, **v: "- `aerial`: x")
    stats = rescore.rescore_topic(conn, None, topic)
    assert stats["batches_failed"] == 1 and verdict(conn, 1)["rescored_at"] is None
