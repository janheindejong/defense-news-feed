import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app import digest
from app.topics import Topic
from tests.conftest import add_article, add_digest, add_score

FILLER = "Dit is een zin met inhoud over drones en defensie. " * 12


def article(article_id, final_url=None):
    return {"id": article_id, "url": f"https://news.google.com/rss/articles/{article_id}", "final_url": final_url}


BY_ID = {1: article(1, "https://publisher.example/one"), 2: article(2)}


def test_validate_replaces_links_and_returns_order():
    text = f"# Kop van de week\n\n**[Twee](article:2).** {FILLER}\n\n- [Een](article:1) en [weer twee](article:2)"
    headline, body, used = digest.validate(text, BY_ID)
    assert headline == "Kop van de week"
    assert used == [2, 1]
    assert "](https://publisher.example/one)" in body
    assert "](https://news.google.com/rss/articles/2)" in body  # no final_url: falls back to url
    assert "article:" not in body


@pytest.mark.parametrize(
    "text, message",
    [
        (f"Kop zonder hekje\n\n[x](article:1) {FILLER}", "headline"),
        ("# Kop\n\n[x](article:1) te kort", "too short"),
        (f"# Kop\n\n[x](article:1) [y](https://elders.example) {FILLER}", "links"),
        (f"# Kop\n\n[x](article:1) zie https://elders.example {FILLER}", "links"),
        (f"# Kop\n\n[x](article:3) {FILLER}", "unknown article 3"),
        (f"# Kop\n\n{FILLER}", "doesn't link"),
    ],
)
def test_validate_rejects_bad_output(text, message):
    with pytest.raises(digest.DigestError, match=message):
        digest.validate(text, BY_ID)


@pytest.mark.parametrize(
    "start, end, expected",
    [
        (datetime(2026, 10, 26), datetime(2026, 11, 1), "26 okt – 1 nov 2026"),
        (datetime(2026, 12, 28), datetime(2027, 1, 3), "28 dec 2026 – 3 jan 2027"),
    ],
)
def test_format_period_is_dutch(start, end, expected):
    assert digest.format_period(start, end) == expected


def test_quiet_week_lists_articles():
    rows = [{"id": 1, "title": "Titel", "url": "https://x.example/1", "final_url": None, "source": "Bron"}]
    headline, body, used = digest.quiet_week(rows)
    assert headline == "Rustige week" and used == [1]
    assert "[Titel](https://x.example/1) *(Bron)*" in body


NOW = datetime.now(timezone.utc)


def test_unsent_draft_is_replaced(conn):
    add_article(conn, 1, status="extracted")
    digest_id = add_digest(conn)
    conn.execute("INSERT INTO digest_articles VALUES (?, 1, 1)", (digest_id,))
    conn.commit()

    assert digest.already_sent_this_week(conn, 1, NOW) is False
    assert conn.execute("SELECT count(*) FROM digests").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM digest_articles").fetchone()[0] == 0  # cascade


def test_partly_sent_digest_is_kept(conn):
    digest_id = add_digest(conn)
    conn.execute("INSERT INTO recipients (id, email) VALUES (1, 'a@example.com')")
    conn.execute("INSERT INTO sends (digest_id, recipient_id, status) VALUES (?, 1, 'sent')", (digest_id,))
    conn.commit()
    assert digest.already_sent_this_week(conn, 1, NOW) is True
    assert conn.execute("SELECT count(*) FROM digests").fetchone()[0] == 1


def test_sent_digest_is_kept(conn):
    add_digest(conn, status="sent")
    assert digest.already_sent_this_week(conn, 1, NOW) is True


def test_no_recent_digest(conn):
    assert digest.already_sent_this_week(conn, 1, NOW) is False


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://eng.lsm.lv/article/society/defence/01.06.2026-nato-diana-2027-applications-open.a649626/", date(2026, 6, 1)),
        ("https://www.nato.int/en/news/articles/2026/10/29/diana-ukraine", date(2026, 10, 29)),
        ("https://www.defensie.nl/nieuws/20261029-innovatiehubs", date(2026, 10, 29)),
        ("https://example.com/news/2026-10-29-drones", date(2026, 10, 29)),
        ("https://thedefender.media/en/2026/10/germany-bars-procurement/", date(2026, 10, 31)),
        ("https://www.armyrecognition.com/news/army-news/2026/nato-picks-alta-ares", None),
        ("https://www.defensie.nl/magazines/defensiekrant/2026/editie-29/02_usv", None),
        ("https://example.com/news/12345678-drones", None),
        ("https://example.com/2026/13/99/invalid", None),
        ("https://news.google.com/rss/articles/CBMi20240101abc", None),
    ],
)
def test_url_date(url, expected):
    assert digest.url_date(url) == expected


@pytest.mark.parametrize(
    "now, expected",
    [
        (datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc), datetime(2026, 12, 17, 23, 0, tzinfo=timezone.utc)),  # Friday
        (datetime(2026, 12, 17, 22, 59, tzinfo=timezone.utc), datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)),
        (datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc), datetime(2026, 12, 17, 23, 0, tzinfo=timezone.utc)),  # Monday
        (datetime(2026, 7, 10, 5, 0, tzinfo=timezone.utc), datetime(2026, 7, 9, 22, 0, tzinfo=timezone.utc)),  # summer time
    ],
)
def test_week_start_is_friday_midnight_in_amsterdam(now, expected):
    assert digest.week_start(now) == expected


def test_last_weeks_late_edition_is_not_this_weeks(conn):
    """Last week's edition, made on Saturday evening, doesn't stop this Friday's."""
    digest_id = add_digest(conn, status="sent")
    conn.execute("UPDATE digests SET created_at = '2026-12-12T19:45:26Z' WHERE id = ?", (digest_id,))
    conn.commit()
    friday = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
    assert digest.already_sent_this_week(conn, 1, friday) is False
    assert digest.already_sent_this_week(conn, 1, datetime(2026, 12, 17, 20, 0, tzinfo=timezone.utc)) is True


def test_monday_edition_does_not_stop_the_first_friday(conn):
    """The switch from Monday to Friday: the edition of Monday 14 Dec doesn't stop Friday 18 Dec's."""
    digest_id = add_digest(conn, status="sent")
    conn.execute("UPDATE digests SET created_at = '2026-12-14T06:05:00Z' WHERE id = ?", (digest_id,))
    conn.commit()
    assert digest.already_sent_this_week(conn, 1, datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)) is False


def test_already_sent_is_per_topic(conn):
    add_digest(conn, topic_id=2, status="sent")
    assert digest.already_sent_this_week(conn, 1, NOW) is False
    assert digest.already_sent_this_week(conn, 2, NOW) is True


START = datetime(2026, 11, 1, 7, tzinfo=timezone.utc)
END = datetime(2026, 11, 9, 7, tzinfo=timezone.utc)


def in_period(conn):
    conn.execute("UPDATE articles SET published_at = '2026-11-05T10:00:00Z'")
    conn.commit()


def test_candidates_leave_out_urls_dated_before_the_period(conn):
    add_article(conn, 1, status="failed", final_url="https://example.com/01.06.2026-old-news")
    add_article(conn, 2, status="extracted", final_url="https://example.com/2026/11/05/new-news")
    add_article(conn, 3, status="extracted", url="https://example.com/undated")
    for i in (1, 2, 3):
        add_score(conn, i)
    in_period(conn)
    assert {a["id"] for a in digest.candidates(conn, 1, START, END)} == {2, 3}


def test_candidates_follow_the_topic_verdict_and_overrides(conn):
    for i in range(1, 6):
        add_article(conn, i, status="extracted")
    in_period(conn)
    add_score(conn, 1, score=7)                                       # selected
    add_score(conn, 2, score=3, status="rejected")                    # rejected
    add_score(conn, 3, score=2, status="rejected", override="include")
    add_score(conn, 4, score=9, override="exclude")
    add_score(conn, 5, topic_id=2, score=9)                           # other topic only

    rows = digest.candidates(conn, 1, START, END)
    assert [a["id"] for a in rows] == [3, 1]  # included by hand first, then by score
    assert rows[1]["relevance_score"] == 7


def test_article_can_be_in_digests_of_two_topics(conn):
    add_article(conn, 1, status="extracted")
    in_period(conn)
    add_score(conn, 1, topic_id=1)
    add_score(conn, 1, topic_id=2)
    digest_id = add_digest(conn, topic_id=1, status="sent")
    conn.execute("INSERT INTO digest_articles VALUES (?, 1, 1)", (digest_id,))

    assert digest.candidates(conn, 1, START, END) == []
    assert [a["id"] for a in digest.candidates(conn, 2, START, END)] == [1]


def test_previous_articles_only_sent_editions_of_the_same_feed(conn):
    for i in (1, 2, 3, 4):
        add_article(conn, i, title=f"Story {i}")
    conn.execute("UPDATE articles SET summary = 'A summary.' WHERE id = 1")
    sent = add_digest(conn, topic_id=1, status="sent")
    draft = add_digest(conn, topic_id=1, status="draft")
    partly = add_digest(conn, topic_id=1, status="draft")
    other_feed = add_digest(conn, topic_id=2, status="sent")
    conn.execute("INSERT INTO recipients (id, email) VALUES (1, 'a@example.com')")
    conn.execute("INSERT INTO sends (digest_id, recipient_id, status) VALUES (?, 1, 'sent')", (partly,))
    for digest_id, article_id in ((sent, 1), (draft, 2), (partly, 3), (other_feed, 4)):
        conn.execute("INSERT INTO digest_articles VALUES (?, ?, 1)", (digest_id, article_id))
    conn.commit()

    assert sorted(r["id"] for r in digest.previous_articles(conn, 1)) == [1, 3]
    assert [r["id"] for r in digest.previous_articles(conn, 2)] == [4]


def test_previous_articles_limited_to_recent_editions(conn):
    for i, created in ((1, "2026-10-01T06:00:00Z"), (2, "2026-11-02T06:00:00Z"), (3, "2026-11-09T06:00:00Z")):
        add_article(conn, i)
        digest_id = add_digest(conn, topic_id=1, status="sent")
        conn.execute("UPDATE digests SET created_at = ? WHERE id = ?", (created, digest_id))
        conn.execute("INSERT INTO digest_articles VALUES (?, ?, 1)", (digest_id, i))
    conn.commit()
    now = datetime(2026, 11, 16, 7, tzinfo=timezone.utc)
    assert [r["id"] for r in digest.previous_articles(conn, 1, now)] == [3, 2]


def test_previous_articles_include_only_the_predecessor_named_in_replaces(conn):
    add_article(conn, 1)
    old_topic = add_digest(conn, topic_id=1, status="sent")
    conn.execute("INSERT INTO digest_articles VALUES (?, 1, 1)", (old_topic,))
    conn.execute("UPDATE topics SET active = 0 WHERE id = 1")
    conn.commit()
    assert [r["id"] for r in digest.previous_articles(conn, 2, replaces=("autonomous-systems",))] == [1]
    assert digest.previous_articles(conn, 2) == []  # an inactive topic it doesn't replace stays out


def make_article(article_id, *, full_text="text", summary="A summary.", rss_summary=None, score=8):
    return {"id": article_id, "title": f"Story {article_id}", "source": "S", "published_at": "2026-11-16T00:00:00Z",
            "relevance_score": score, "relevance_reason": "r", "tags": "[]",
            "status": "extracted" if full_text else "failed", "full_text": full_text, "summary": summary,
            "rss_summary": rss_summary, "url": f"https://example.com/{article_id}", "final_url": None}


def test_format_plan_request_lists_covered_stories_first():
    covered = [{"title": "Earlier USV order", "source": "Naval News", "edition_date": "2026-11-09T06:00:00Z",
                "summary": "x " * 400, "rss_summary": None}]
    text = digest.format_plan_request([make_article(7)], covered)
    assert text.index("# Already covered") < text.index("# This week's articles (1)")
    assert "- [2026-11-09 edition] Earlier USV order (Naval News): x x" in text
    assert len(text.split("Naval News): ")[1].split("\n")[0]) <= digest.PREVIOUS_SUMMARY_CHARS + 1
    assert "first edition" in digest.format_plan_request([make_article(7)])


def test_plan_request_has_summaries_not_full_texts():
    text = digest.format_plan_request([
        make_article(1, full_text="SECRET FULL TEXT"),
        make_article(2, full_text=None, summary=None, rss_summary="Feed snippet"),
        make_article(3, summary=None),
    ])
    assert "SECRET FULL TEXT" not in text
    assert "full text: available\nsummary:\nA summary." in text
    assert "full text: unavailable\nsnippet only:\nFeed snippet" in text
    assert "full text: available\nsnippet only:\nStory 3" in text  # downloaded, but no summary yet


def plan_json(top=((1,),), short=(), contexts=None, angle="Why it matters"):
    """contexts: {index of a top story: its context ids}."""
    contexts = contexts or {}
    return json.dumps({"themes": ["Drones"], "short_items": [{"article_ids": list(ids)} for ids in short],
                       "top_stories": [{"source_ids": list(ids), "context_ids": list(contexts.get(n, [])),
                                        "angle": angle} for n, ids in enumerate(top)]})


def story(sources, context=None, angle="Why it matters"):
    return digest.TopStory(sources=list(sources), context=context, angle=angle)


def test_parse_plan_reads_every_source_and_context_of_the_top_stories():
    by_id = {i: make_article(i) for i in range(1, 15)}
    by_id[9] = make_article(9, full_text=None)
    by_id[10] = make_article(10, full_text=None)
    plan = digest.parse_plan(plan_json(top=[(1, 9, 2), (3,), (4,)], short=[(5,), (10,)], contexts={1: [6]}), by_id)
    assert plan.top == [story([1, 9, 2]), story([3], 6), story([4])]
    assert plan.short == [[5], [10]]
    assert plan.read == [1, 2, 3, 6, 4]  # sources and context articles with a text; no short items
    assert plan.article_ids() == [1, 9, 2, 3, 6, 4, 5, 10]
    assert plan.linkable(plan.top[0]) == {1, 2} and plan.linkable(plan.top[1]) == {3, 6}


def test_parse_plan_trims_sources_and_context():
    by_id = {i: make_article(i) for i in range(1, 15)}
    by_id[8] = make_article(8, full_text=None)
    many = digest.parse_plan(plan_json(top=[tuple(range(1, 7))], contexts={0: [7, 9]}), by_id)
    assert many.top == [story([1, 2, 3, 4][:digest.MAX_SOURCES], 7)]  # the first sources; one context article
    no_text = digest.parse_plan(plan_json(top=[(1,)], contexts={0: [8]}), by_id)
    assert no_text.top == [story([1])]  # a context article must be read, so one without a text is left out


def test_parse_plan_leaves_out_unknown_articles():
    by_id = {i: make_article(i) for i in range(1, 5)}
    plan = digest.parse_plan(plan_json(top=[(6004, 1, 2), (3,)], short=[(6004,), (4, 77)]), by_id)
    assert plan.top == [story([1, 2]), story([3])]
    assert plan.short == [[4]]  # the item with only an unknown article is gone
    assert plan.read == [1, 2, 3]


def test_plan_schema_allows_only_the_candidates():
    schema = digest.plan_schema({7: None, 3: None})
    top = schema["properties"]["top_stories"]["items"]["properties"]
    short = schema["properties"]["short_items"]["items"]["properties"]["article_ids"]
    for ids in (top["source_ids"], top["context_ids"], short):
        assert ids["items"] == {"type": "integer", "enum": [3, 7]}


@pytest.mark.parametrize("text, message", [
    ("not json", "valid JSON"),
    (plan_json(top=[]), "0 top stories"),
    (plan_json(top=[(1,), (2,), (3,), (4,)]), "4 top stories"),
    (plan_json(short=[(i,) for i in range(2, 9)]), "7 short items"),
    (plan_json(top=[(42,)]), "0 top stories"),  # its only article is unknown, so it's left out
    (plan_json(top=[(1,)], short=[(1,)]), "two items"),
    (plan_json(top=[(1,), (2,)], contexts={0: [2]}), "two items"),  # a context article is an item's too
    (plan_json(top=[(9,)]), "no source with a full text"),
])
def test_parse_plan_rejects_bad_plans(text, message):
    by_id = {i: make_article(i) for i in range(1, 10)}
    by_id[9] = make_article(9, full_text=None)
    with pytest.raises(digest.DigestError, match=message):
        digest.parse_plan(text, by_id)


def test_write_request_follows_the_plan():
    by_id = {1: make_article(1, full_text="FULL ONE"), 2: make_article(2, full_text="FULL TWO", summary="Sum two"),
             3: make_article(3, full_text="FULL THREE", summary="Sum three"),
             5: make_article(5, full_text="FULL FIVE")}
    plan = digest.Plan(themes=["Drone walls"], top=[story([1, 2], 5, "Angle one")], short=[[3]], read=[1, 5])
    text = digest.format_write_request(plan, by_id)
    assert "- Drone walls" in text and "1. sources 1, 2; context article 5. Angle: Angle one" in text
    assert "FULL ONE" in text and "FULL FIVE" in text and "FULL TWO" not in text and "Sum two" in text
    assert "Sum three" in text and "FULL THREE" not in text  # short items: the summary only
    assert text.index('<article id="1">') < text.index('<article id="2">') < text.index('<article id="3">')


def test_top_stories_must_link_a_read_full_text():
    by_id = {1: make_article(1), 2: make_article(2)}
    body = ("# Kop\n\nIntro.\n\n## Belangrijkste nieuws\n\n**[Een](article:{top}).** " + "x" * 400 +
            "\n\n## Kort\n\n- **[Twee](article:{short})**: zin. *(S)*")
    digest.validate(body.format(top=1, short=2), by_id, full_texts={1})
    with pytest.raises(digest.DigestError, match="full text wasn't read"):
        digest.validate(body.format(top=2, short=1), by_id, full_texts={1})


def test_a_top_story_links_only_its_own_articles():
    by_id = {i: make_article(i) for i in range(1, 6)}
    stories = [{1, 2}, {3, 4}]
    body = ("# Kop\n\n**Intro** met [een link](article:1).\n\n## Belangrijkste nieuws\n\n"
            "**[Een](article:1).** Tekst met [een tweede bron](article:{second}). " + "x" * 400 + "\n\n"
            "> **Waarom mogelijk relevant:** Daarom.\n\n"
            "**[Drie](article:3).** En [context](article:4).\n\n## Kort\n\n- **[Vijf](article:5)**: zin.")
    full = {1, 2, 3, 4}
    _, md, used = digest.validate(body.format(second=2), by_id, full_texts=full, stories=stories)
    assert used == [1, 2, 3, 4, 5]
    with pytest.raises(digest.DigestError, match="belongs to another item"):
        digest.validate(body.format(second=4), by_id, full_texts=full, stories=stories)
    unlinked = body.format(second=2).replace("**[Drie](article:3).**", "**Drie.**")
    with pytest.raises(digest.DigestError, match="title isn't a link"):
        digest.validate(unlinked, by_id, full_texts=full, stories=stories)
    with pytest.raises(digest.DigestError, match="isn't a read source"):
        digest.validate(body.format(second=2).replace("[Een](article:1)", "[Een](article:5)"), by_id,
                        full_texts=full | {5}, stories=stories)


class FakeResponse:
    def __init__(self, text):
        self.stop_reason = "end_turn"
        self.content = [SimpleNamespace(type="text", text=text)]
        self.usage = SimpleNamespace(input_tokens=100, output_tokens=10)


def test_digest_is_planned_then_written(conn, monkeypatch, tmp_path):
    for i in (1, 2, 3, 4):
        add_article(conn, i, status="extracted", full_text=f"FULL {i}")
        add_score(conn, i, topic_id=1, score=9 - i)
    conn.execute("UPDATE articles SET published_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'), "
                 "summary = 'Sum ' || id")
    conn.commit()
    requests = []

    def fake_ask(client, system, request, **extra):
        requests.append((system, request, extra))
        if "format" in extra["output_config"]:
            return FakeResponse(plan_json(top=[(2, 3)], short=[(4,)]))
        return FakeResponse("# Kop\n\nIntro.\n\n## Belangrijkste nieuws\n\n**[Twee](article:2).** " + "x" * 400 +
                            "\n\n## Kort\n\n- **[Vier](article:4)**: zin. *(S)*")

    monkeypatch.setattr(digest, "ask", fake_ask)
    monkeypatch.setattr(digest.llm, "client", lambda: None)
    monkeypatch.setattr(digest, "PREVIEW_DIR", tmp_path)
    topic = SimpleNamespace(id=1, slug="t", subject="T Digest", replaces=(), render=lambda name, **v: f"{name} prompt")
    stats = digest.digest_topic(conn, topic)

    (plan_system, plan_request, plan_extra), (write_system, write_request, _) = requests
    plan_ids = plan_extra["output_config"]["format"]["schema"]["properties"]["short_items"]["items"]
    plan_ids = plan_ids["properties"]["article_ids"]["items"]
    assert plan_ids["enum"] == [1, 2, 3, 4]  # only the candidates can be named
    assert plan_system == "digest_plan prompt" and write_system == "digest prompt"
    assert "FULL" not in plan_request and "Sum 1" in plan_request  # the plan sees every candidate as a summary
    assert "FULL 2" in write_request and "FULL 3" in write_request and "FULL 4" not in write_request
    assert "Sum 1" not in write_request  # not in the plan
    row = conn.execute("SELECT articles_read, model_used FROM digests WHERE id = ?", (stats["digest_id"],)).fetchone()
    assert row["articles_read"] == 2 and row["model_used"] == digest.MODEL  # both sources of the top story
    used = [r[0] for r in conn.execute("SELECT article_id FROM digest_articles ORDER BY position")]
    assert used == [2, 4]
    assert stats["plan"]["read"] == [2, 3]
    filed = conn.execute("SELECT stage, topic_id, input_tokens FROM llm_calls ORDER BY id").fetchall()
    assert [tuple(r) for r in filed] == [("digest_plan", 1, 100), ("digest_write", 1, 100)]


def test_one_failing_topic_doesnt_stop_the_others(conn, monkeypatch):
    def fake_prepare(conn, topic, now):
        if topic.slug == "space":
            raise digest.DigestError("no valid plan")
        return None  # this week's digest was already sent

    monkeypatch.setattr(digest, "prepare", fake_prepare)
    monkeypatch.setattr(digest.topics, "load_topics", lambda: [
        Topic("autonomous-systems", "Autonomous Systems", "Autonomous Systems Digest"),
        Topic("space", "Space", "Space Digest"),
    ])
    with pytest.raises(digest.TopicsFailed) as failed:
        digest.run(conn)
    assert failed.value.failed == ["space"]
    assert failed.value.stats["autonomous-systems"] == {"skipped": "already sent this week"}
    assert "no valid plan" in failed.value.stats["space"]["error"]
