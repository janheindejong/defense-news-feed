import pytest

from app import feeds, topics
from app.topics import Topic
from tests.conftest import apply_schema

HEADER = "| Slug | Name | Subject | Active |\n|---|---|---|---|\n"


@pytest.fixture
def topic_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(topics, "TOPICS_DIR", tmp_path / "topics")
    for slug in ("alpha", "beta"):
        d = tmp_path / "topics" / slug
        d.mkdir(parents=True)
        for name in ("context.md", "triage.md", "digest.md"):
            (d / name).write_text(f"{slug} {name}")
    return tmp_path


def write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_load_topics(topic_dir):
    path = write(topic_dir / "topics.md", HEADER + "| alpha | Alpha | Alpha Digest | yes |\n| beta | Beta | B | no |\n")
    loaded = topics.load_topics(path)
    assert [(t.slug, t.active) for t in loaded] == [("alpha", True), ("beta", False)]


@pytest.mark.parametrize(
    "rows, message",
    [
        ("| Alpha | A | A | yes |\n", "lowercase"),
        ("| alpha | A | A | yes |\n| alpha | A | A | yes |\n", "duplicate"),
        ("| alpha | A | A | maybe |\n", "yes' or 'no"),
        ("| gamma | G | G | yes |\n", "missing config/topics/gamma/context.md"),
        ("| alpha | A | A | no |\n", "no active topics"),
    ],
)
def test_load_topics_rejects_bad_rows(topic_dir, rows, message):
    with pytest.raises(ValueError, match=message):
        topics.load_topics(write(topic_dir / "topics.md", HEADER + rows))


def test_real_topics_file_parses():
    assert any(t.slug == "autonomous-systems" and t.active for t in topics.load_topics())


FEEDS = "| Name | URL | Notes |\n|--|--|--|\n"


def test_topic_feeds_are_added_and_must_be_unique(topic_dir):
    shared = write(topic_dir / "feeds.md", FEEDS + "| S | https://s.example/feed | |\n")
    alpha, beta = Topic("alpha", "A", "A"), Topic("beta", "B", "B")
    write(alpha.feeds_path, FEEDS + "| A | https://a.example/feed | extra |\n")

    loaded = feeds.load_all_feeds([alpha, beta], shared)  # beta has no feeds.md: fine
    assert [(f.url, f.topic) for f in loaded] == [("https://s.example/feed", None), ("https://a.example/feed", "alpha")]

    write(beta.feeds_path, FEEDS + "| Again | https://s.example/feed | |\n")
    with pytest.raises(ValueError, match="both feeds.md and topics/beta/feeds.md"):
        feeds.load_all_feeds([alpha, beta], shared)


def test_sync_topics_deactivates_removed(conn):
    topics.sync_topics(conn, [Topic("autonomous-systems", "AS", "AS Digest"), Topic("new", "New", "New Digest")])
    rows = {r["slug"]: (r["name"], r["active"]) for r in conn.execute("SELECT * FROM topics")}
    assert rows == {"autonomous-systems": ("AS", 1), "space": ("Space", 0), "new": ("New", 1)}


def test_migration_003_moves_scores_to_topic_one():
    import sqlite3
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    apply_schema(db, up_to=2)
    db.executescript("""
        INSERT INTO sources (id, name, url) VALUES (1, 'F', 'https://f.example');
        INSERT INTO articles (id, source_id, url, url_hash, title, status, relevance_score, relevance_reason, tags)
        VALUES (1, 1, 'u1', 'h1', 'T1', 'extracted', 8, 'Good.', '["aerial"]'),
               (2, 1, 'u2', 'h2', 'T2', 'rejected', 9, 'Duplicate of #1. Same story.', '[]'),
               (3, 1, 'u3', 'h3', 'T3', 'new', NULL, NULL, NULL);
        INSERT INTO recipients (id, email) VALUES (1, 'a@example.com');
        INSERT INTO digests (period_start, period_end, subject, body_md, body_html) VALUES ('a', 'b', 's', 'm', 'h');
    """)
    db.executescript((topics.llm.CONFIG_DIR.parent / "db" / "003_topics.sql").read_text())

    rows = [dict(r) for r in db.execute(
        "SELECT article_id, topic_id, score, reason, status, duplicate_of FROM article_topics ORDER BY 1")]
    assert rows == [
        {"article_id": 1, "topic_id": 1, "score": 8, "reason": "Good.", "status": "selected", "duplicate_of": None},
        {"article_id": 2, "topic_id": 1, "score": 9, "reason": "Same story.", "status": "rejected", "duplicate_of": 1},
    ]
    assert "relevance_score" not in {r["name"] for r in db.execute("PRAGMA table_info(articles)")}
    assert db.execute("SELECT topic_id FROM digests").fetchone()[0] == 1
    assert tuple(db.execute("SELECT recipient_id, topic_id FROM subscriptions").fetchone()) == (1, 1)
