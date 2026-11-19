import pytest

from app import feeds, topics
from app.topics import Topic
from tests.conftest import apply_schema

HEADER = "| Slug | Name | Subject | Division | Active |\n|---|---|---|---|---|\n"


@pytest.fixture
def topic_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(topics, "TOPICS_DIR", tmp_path / "topics")
    monkeypatch.setattr(topics, "DIVISIONS_DIR", tmp_path / "divisions")
    (tmp_path / "divisions" / "div").mkdir(parents=True)
    (tmp_path / "divisions" / "div" / "context.md").write_text("<!-- note -->div context")
    (tmp_path / "divisions" / "div" / "triage.md").write_text("div triage")
    for slug in ("alpha", "beta"):
        d = tmp_path / "topics" / slug
        d.mkdir(parents=True)
        (d / "context.md").write_text(f"{slug} context")
    (tmp_path / "topics" / "alpha" / "triage.md").write_text("alpha's own triage")
    return tmp_path


def test_topic_prompts_fall_back_to_shared(topic_dir):
    alpha, beta = Topic("alpha", "Alpha", "A"), Topic("beta", "Beta", "B")
    assert alpha.prompt_path("triage") == topic_dir / "topics" / "alpha" / "triage.md"
    assert beta.prompt_path("triage") == topics.llm.PROMPTS_DIR / "triage.md"
    assert beta.prompt_path("digest") == topics.llm.PROMPTS_DIR / "digest.md"


def test_context_is_shared_plus_own(topic_dir, monkeypatch):
    monkeypatch.setattr(topics, "SHARED_CONTEXT", topic_dir / "shared.md")
    (topic_dir / "shared.md").write_text("<!-- note -->Shared part")
    assert Topic("beta", "Beta", "B").context() == "Shared part\n\nbeta context"
    assert Topic("beta", "Beta", "B", division="div").context() == "Shared part\n\ndiv context\n\nbeta context"


def test_prompts_come_from_the_most_specific_layer(topic_dir):
    alpha, beta = Topic("alpha", "A", "A", division="div"), Topic("beta", "B", "B", division="div")
    assert alpha.prompt_path("triage") == topic_dir / "topics" / "alpha" / "triage.md"  # topic beats division
    assert beta.prompt_path("triage") == topic_dir / "divisions" / "div" / "triage.md"
    assert beta.prompt_path("digest") == topics.llm.PROMPTS_DIR / "digest.md"


def write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_load_topics(topic_dir):
    path = write(topic_dir / "topics.md", HEADER + "| alpha | Alpha | Alpha Digest |  | yes |\n| beta | Beta | B |  | no |\n")
    loaded = topics.load_topics(path)
    assert [(t.slug, t.active) for t in loaded] == [("alpha", True), ("beta", False)]


@pytest.mark.parametrize(
    "rows, message",
    [
        ("| Alpha | A | A |  | yes |\n", "lowercase"),
        ("| alpha | A | A |  | yes |\n| alpha | A | A |  | yes |\n", "duplicate"),
        ("| alpha | A | A |  | maybe |\n", "yes' or 'no"),
        ("| gamma | G | G |  | yes |\n", "missing config/topics/gamma/context.md"),
        ("| gamma | G | G |  | no |\n| alpha | A | A |  | yes |\n", None),  # inactive: files not needed
        ("| alpha | A | A |  | no |\n", "no active topics"),
        ("| alpha | A | A | nope | yes |\n", "missing directory config/divisions/nope/"),
        ("| alpha | A | A | Div | yes |\n", "division 'Div' must be lowercase"),
        ("| alpha | A | A | div | yes |\n", None),
    ],
)
def test_load_topics_rejects_bad_rows(topic_dir, rows, message):
    path = write(topic_dir / "topics.md", HEADER + rows)
    if message is None:
        topics.load_topics(path)
        return
    with pytest.raises(ValueError, match=message):
        topics.load_topics(path)


def test_real_topics_file_parses():
    loaded = {t.slug: (t.active, t.division) for t in topics.load_topics()}
    assert loaded == {"autonomous-systems": (False, "asds"), "autonomous-systems-marine": (True, "asds"),
                      "autonomous-systems-landmacht": (True, "asds"), "autonomous-systems-luchtmacht": (True, "asds"),
                      "modelling-simulation": (True, "asds"), "navigation-pnt": (True, "asds"),
                      "unmanned-systems-c2": (True, "asds")}


def test_migration_005_renames_slugs_and_keeps_subscriptions():
    import sqlite3
    db = sqlite3.connect(":memory:")
    apply_schema(db, up_to=4)
    db.executescript("""
        INSERT INTO recipients (id, email) VALUES (1, 'a@example.com');
        INSERT INTO subscriptions (recipient_id, topic_id) SELECT 1, id FROM topics WHERE slug = 'marine';
    """)
    ids = dict(db.execute("SELECT slug, id FROM topics").fetchall())
    db.executescript((topics.llm.CONFIG_DIR.parent / "db" / "005_rename_topic_slugs.sql").read_text())
    after = dict(db.execute("SELECT slug, id FROM topics").fetchall())
    assert after == {"autonomous-systems": ids["autonomous-systems"], "autonomous-systems-marine": ids["marine"],
                     "autonomous-systems-landmacht": ids["landmacht"],
                     "autonomous-systems-luchtmacht": ids["lucht-en-ruimte"]}
    assert db.execute("SELECT topic_id FROM subscriptions").fetchone()[0] == ids["marine"]
    assert set(after) <= {t.slug for t in topics.load_topics()}  # every migrated slug is in the config


def test_migration_004_subscribes_current_readers_to_the_three_feeds():
    import sqlite3
    db = sqlite3.connect(":memory:")
    apply_schema(db, up_to=3)
    db.executescript("""
        INSERT INTO recipients (id, email) VALUES (1, 'a@example.com'), (2, 'b@example.com');
        INSERT INTO subscriptions (recipient_id, topic_id) VALUES (1, 1);
    """)
    db.executescript((topics.llm.CONFIG_DIR.parent / "db" / "004_split_autonomous_systems.sql").read_text())
    rows = db.execute("SELECT r.email, t.slug FROM subscriptions s JOIN recipients r ON r.id = s.recipient_id "
                      "JOIN topics t ON t.id = s.topic_id ORDER BY 1, 2").fetchall()
    assert rows == [("a@example.com", "autonomous-systems"), ("a@example.com", "landmacht"),
                    ("a@example.com", "lucht-en-ruimte"), ("a@example.com", "marine")]
    assert db.execute("SELECT active FROM topics WHERE slug = 'autonomous-systems'").fetchone()[0] == 0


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


def test_division_feeds_are_added_once(topic_dir):
    shared = write(topic_dir / "feeds.md", FEEDS + "| S | https://s.example/feed | |\n")
    write(topic_dir / "divisions" / "div" / "feeds.md", FEEDS + "| D | https://d.example/feed | |\n")
    alpha, beta = Topic("alpha", "A", "A", division="div"), Topic("beta", "B", "B", division="div")
    loaded = feeds.load_all_feeds([alpha, beta], shared)
    assert [(f.url, f.topic) for f in loaded] == [("https://s.example/feed", None), ("https://d.example/feed", None)]
    assert [f.url for f in feeds.load_all_feeds([Topic("gamma", "G", "G")], shared)] == ["https://s.example/feed"]

    write(alpha.feeds_path, FEEDS + "| Again | https://d.example/feed | |\n")
    with pytest.raises(ValueError, match="both divisions/div/feeds.md and topics/alpha/feeds.md"):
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
