from types import SimpleNamespace

import pytest

from app import costs, digest, llm, rescore, summarize, triage
from tests.conftest import add_article, add_score

PRICES = {"haiku": costs.Price(input=1.0, output=10.0, cache_read=0.1, cache_write=2.0)}


def usage(input_tokens=1000, output_tokens=100, cache_read=0, cache_write=0):
    return SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens,
                           cache_read_input_tokens=cache_read, cache_creation_input_tokens=cache_write)


def calls(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM llm_calls ORDER BY id")]


def file_call(conn, stage, *, topic_id=None, article_id=None, model="haiku", called_at="2026-11-10T12:00:00Z",
              tokens=1_000_000):
    conn.execute(
        "INSERT INTO llm_calls (called_at, stage, topic_id, article_id, model, input_tokens, output_tokens) "
        "VALUES (?, ?, ?, ?, ?, ?, 0)",
        (called_at, stage, topic_id, article_id, model, tokens),
    )
    conn.commit()


def test_record_usage_files_every_kind_of_token(conn):
    llm.record_usage(conn, "triage", "haiku", usage(cache_read=500, cache_write=200), topic_id=1)
    llm.record_usage(conn, "triage", "haiku", None, topic_id=1)  # no response: nothing to file
    [row] = calls(conn)
    assert (row["stage"], row["topic_id"], row["model"]) == ("triage", 1, "haiku")
    assert (row["input_tokens"], row["output_tokens"], row["cache_read_tokens"], row["cache_write_tokens"]) == \
        (1000, 100, 500, 200)
    assert row["called_at"].endswith("Z")


def test_rescore_files_answered_batches_also_when_rejected(conn, monkeypatch):
    add_article(conn, 1, status="extracted")
    conn.execute("UPDATE articles SET summary = 'S' WHERE id = 1")
    add_score(conn, 1)
    answers = iter([triage.TriageError("response hit max_tokens", usage(output_tokens=8000))])

    def fake_ask(*args):
        raise next(answers)

    monkeypatch.setattr(triage, "ask", fake_ask)
    topic = SimpleNamespace(id=1, slug="t", render=lambda name, **v: "- `aerial`: x")
    rescore.rescore_topic(conn, None, topic)
    [row] = calls(conn)
    assert (row["stage"], row["topic_id"], row["output_tokens"]) == ("rescore", 1, 8000)


def test_summarize_files_each_call_with_its_article(conn, monkeypatch):
    add_article(conn, 1, status="extracted", full_text="Text")
    response = SimpleNamespace(stop_reason="end_turn", usage=usage(),
                               content=[SimpleNamespace(type="text", text="A summary.")])
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: response))
    monkeypatch.setattr(summarize.llm, "client", lambda: client)
    monkeypatch.setattr(summarize.llm, "render_prompt", lambda name: "prompt")
    summarize.run(conn)
    [row] = calls(conn)
    assert (row["stage"], row["topic_id"], row["article_id"], row["model"]) == \
        ("summarize", None, 1, summarize.MODEL)


def test_digest_calls_are_filed_as_the_model_that_answered(conn):
    response = SimpleNamespace(model="claude-sonnet-5", usage=usage())
    digest.record(conn, "digest_write", SimpleNamespace(id=2), response)
    digest.record(conn, "digest_plan", SimpleNamespace(id=2), SimpleNamespace(usage=usage()))  # no model reported
    assert [(r["stage"], r["topic_id"], r["model"]) for r in calls(conn)] == \
        [("digest_write", 2, "claude-sonnet-5"), ("digest_plan", 2, digest.MODEL)]


def test_price_of_a_call():
    row = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_tokens": 1_000_000,
           "cache_write_tokens": 500_000}
    assert PRICES["haiku"].of(row) == pytest.approx(1.0 + 1.0 + 0.1 + 1.0)


def test_bill_per_topic_and_stage(conn):
    file_call(conn, "triage", topic_id=1)
    file_call(conn, "digest_write", topic_id=2)
    file_call(conn, "rescore", topic_id=1, called_at="2026-11-01T00:00:00Z")  # before the period
    file_call(conn, "triage", topic_id=1, model="unknown-model")

    result = costs.bill(conn, "2026-11-03T00:00:00Z", "2026-11-17T00:00:00Z", PRICES)

    assert result.topic(1) == pytest.approx(1.0) and result.topic(2) == pytest.approx(1.0)
    assert result.stage("digest_write") == pytest.approx(1.0) and result.total == pytest.approx(2.0)
    assert result.calls == 3 and result.unpriced_calls == 1


def test_a_summary_is_shared_by_the_topics_that_selected_it_at_the_first_look(conn):
    for i in (1, 2, 3):
        add_article(conn, i, status="extracted")
    add_score(conn, 1, topic_id=1, score=8)
    add_score(conn, 1, topic_id=2, score=3, status="rejected", override="include")
    add_score(conn, 2, topic_id=1, score=2, status="rejected")   # dropped by the second look...
    conn.execute("UPDATE article_topics SET triage_score = 7 WHERE article_id = 2")  # ...selected by the first
    add_score(conn, 3, topic_id=1, score=3, status="rejected")   # claimed by no topic
    for i in (1, 2, 3):
        file_call(conn, "summarize", article_id=i)

    result = costs.bill(conn, "2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z", PRICES)

    assert result.costs[1]["summarize"] == pytest.approx(0.5 + 1.0)
    assert result.costs[2]["summarize"] == pytest.approx(0.5)
    assert result.topic(None) == pytest.approx(1.0)  # unassigned, so the total is still the bill
    assert result.total == pytest.approx(3.0)


def test_prices_file_covers_the_models_in_use():
    prices = costs.load_prices()
    assert {triage.MODEL, summarize.MODEL, digest.MODEL} <= prices.keys()
    assert all(p.input > 0 and p.output > p.input for p in prices.values())


def test_the_editor_in_chiefs_calls_are_shared_over_its_division(conn):
    conn.execute("UPDATE topics SET division = 'asds'")
    conn.execute("INSERT INTO llm_calls (called_at, stage, division, model, input_tokens, output_tokens) "
                 "VALUES ('2026-11-10T07:00:00Z', 'chief_plan', 'asds', 'haiku', 1000000, 0)")
    conn.execute("INSERT INTO llm_calls (called_at, stage, division, model, input_tokens, output_tokens) "
                 "VALUES ('2026-11-10T07:00:00Z', 'chief_final', 'other', 'haiku', 1000000, 0)")  # no topics
    conn.commit()
    result = costs.bill(conn, "2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z", PRICES)
    assert result.costs[1]["chief_plan"] == pytest.approx(0.5) and result.costs[2]["chief_plan"] == pytest.approx(0.5)
    assert result.topic(None) == pytest.approx(1.0)  # a division without active topics: unassigned
    assert costs.by_role(result.costs[1])["Editor-in-chief (share)"] == pytest.approx(0.5)
