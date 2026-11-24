import json
import re
from types import SimpleNamespace

import pytest

from app import chief, digest
from app.topics import Topic
from tests.conftest import add_article, add_score

FILLER = "Dit is een zin met inhoud over drones en defensie. " * 12
TOPICS = [Topic("autonomous-systems", "Autonomous Systems", "AS Digest", division="asds"),
          Topic("space", "Space", "Space Digest", division="asds")]


def response(text, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)],
                           usage=SimpleNamespace(input_tokens=100, output_tokens=10))


def plan(top, short=(), changes=None, slug=None):
    item = {"themes": ["Drones"], "top_stories": [{"source_ids": list(ids), "context_ids": [], "angle": "Angle"}
                                                  for ids in top],
            "short_items": [{"article_ids": list(ids)} for ids in short]}
    if slug:
        item |= {"slug": slug, "changes": changes or []}
    return item


def edition(top_id, slug):
    return (f"# Kop van {slug}\n\nIntro.\n\n## Belangrijkste nieuws\n\n**[Titel](article:{top_id}).** {FILLER}\n\n"
            "> **Waarom mogelijk relevant:** Daarom.\n\n## Kort\n\n- **[Kort](article:3)**: zin. *(S)*")


@pytest.fixture
def setup(conn, monkeypatch, tmp_path):
    for i in range(1, 7):
        add_article(conn, i, status="extracted", full_text=f"FULL {i}")
        for topic_id in (1, 2):
            add_score(conn, i, topic_id=topic_id, score=9 - i)
    conn.execute("UPDATE articles SET published_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'), "
                 "summary = 'Sum ' || id")
    conn.commit()
    monkeypatch.setattr(digest.topics, "load_topics", lambda: TOPICS)
    monkeypatch.setattr(Topic, "render", lambda self, name, **values: f"{name} prompt")
    monkeypatch.setattr(digest.llm, "client", lambda: None)
    monkeypatch.setattr(digest, "PREVIEW_DIR", tmp_path)
    return conn


def stage_of(extra) -> str:
    """Which call a fake ask is answering: the editor's plan or write, or the editor-in-chief's review or check."""
    if extra.get("model") == chief.MODEL:
        items = extra["output_config"]["format"]["schema"]["properties"]["editions"]["items"]["properties"]
        return "chief_plan" if "top_stories" in items else "chief_final"
    return "digest_plan" if "format" in extra["output_config"] else "digest_write"


def fake_api(monkeypatch, answers):
    """answers: {stage: function(system, request) -> response, or a list of them, one per call}."""
    seen = []

    def ask(client, system, request, model=None, **extra):
        stage = stage_of({"model": model, **extra})
        seen.append((stage, system, request))
        answer = answers[stage]
        if isinstance(answer, list):
            answer = answer.pop(0)
        return answer(system, request)

    monkeypatch.setattr(digest, "ask", ask)
    return seen


def writer():
    """The editors, in topic order: each writes its plan's first top story (main source) and short item 3."""
    slugs = [t.slug for t in TOPICS]

    def write(system, request):
        top_id = int(re.search(r"1\. sources (\d+)", request)[1])
        return response(edition(top_id, slugs.pop(0)))
    return write


def test_the_editor_in_chief_reviews_the_plans_and_checks_the_editions(setup, monkeypatch):
    conn = setup
    seen = fake_api(monkeypatch, {
        # Both editors lead with article 1.
        "digest_plan": lambda s, r: response(json.dumps(plan([(1,)], [(3,)]))),
        "chief_plan": [
            # First answer still has article 1 leading in both: refused, asked again.
            lambda s, r: response(json.dumps({"editions": [plan([(1,)], [(3,)], slug="autonomous-systems"),
                                                           plan([(1,)], [(3,)], slug="space")]})),
            lambda s, r: response(json.dumps({"editions": [
                plan([(1,)], [(3,)], slug="autonomous-systems"),
                {**plan([(2,)], [(3,)], ["Article 1 leads in Autonomous Systems."], slug="space"),
                 "top_stories": [{"source_ids": [2], "context_ids": [], "angle": "Space angle"}]}]})),
        ],
        "digest_write": writer(),
        "chief_final": lambda s, r: response(json.dumps({"editions": [
            {"slug": "autonomous-systems", "headline": "Drone-order bij de landmacht",
             "corrections": [{"find": "Intro.", "replace": "Inleiding."},
                             {"find": "article:1", "replace": "article:2"}],  # touches a link: skipped
             "notes": ["Sterke week."]},
            {"slug": "space", "headline": "een veel te lange kop die nergens op slaat en maar door blijft gaan",
             "corrections": [], "notes": []}]})),
    })

    stats = digest.run(conn)

    assert [stage for stage, _, _ in seen] == ["digest_plan", "digest_plan", "chief_plan", "chief_plan",
                                                "digest_write", "digest_write", "chief_final"]
    plan_request = seen[2][2]
    assert '<newsletter slug="space">' in plan_request and "Sum 1" in plan_request  # sources with their summaries
    assert "## The other candidates" in plan_request and "[6] Article 6" in plan_request
    final_request = seen[6][2]
    assert "# Kop van autonomous-systems" in final_request and "(article:1)" in final_request  # links still as ids

    rows = {r["topic_id"]: r for r in conn.execute("SELECT * FROM digests")}
    as_digest, space_digest = rows[1], rows[2]
    assert as_digest["body_md"].startswith("# Drone-order bij de landmacht\n\nInleiding.")
    assert "](https://example.com/1)" in as_digest["body_md"]  # real links once stored
    assert as_digest["subject"].endswith(": Drone-order bij de landmacht")
    notes = json.loads(as_digest["chief_notes"])
    assert notes == {"plan_changes": [], "notes": ["Sterke week."], "headline_was": "Kop van autonomous-systems",
                     "corrections": [{"find": "Intro.", "replace": "Inleiding."}]}
    assert space_digest["body_md"].startswith("# Kop van space")  # the long headline was refused
    assert "](https://example.com/2)" in space_digest["body_md"]  # the editor-in-chief's top story
    assert json.loads(space_digest["chief_notes"])["plan_changes"] == ["Article 1 leads in Autonomous Systems."]

    filed = conn.execute("SELECT stage, topic_id, division FROM llm_calls WHERE stage LIKE 'chief%'").fetchall()
    assert [tuple(r) for r in filed] == [("chief_plan", None, "asds")] * 2 + [("chief_final", None, "asds")]
    assert stats["editor-in-chief"]["asds"] == {"plans": {"changed": ["space"]},
                                                "final": {"headlines": 1, "corrected": ["autonomous-systems"]}}


def test_without_the_editor_in_chief_the_editors_versions_go_out(setup, monkeypatch):
    conn = setup
    fake_api(monkeypatch, {
        "digest_plan": lambda s, r: response(json.dumps(plan([(1,)], [(3,)]))),
        "chief_plan": lambda s, r: response("", stop_reason="max_tokens"),
        "digest_write": writer(),
        "chief_final": lambda s, r: response("", stop_reason="max_tokens"),
    })
    stats = digest.run(conn)  # no TopicsFailed: the editions are written all the same
    rows = conn.execute("SELECT body_md, chief_notes FROM digests ORDER BY topic_id").fetchall()
    assert [r["body_md"].split("\n")[0] for r in rows] == ["# Kop van autonomous-systems", "# Kop van space"]
    assert "plan review failed" in json.loads(rows[0]["chief_notes"])["error"]
    assert "error" in stats["editor-in-chief"]["asds"]["plans"] and "error" in stats["editor-in-chief"]["asds"]["final"]


def test_a_story_leads_in_one_topic_only():
    plans = {"a": digest.Plan(["t"], [digest.TopStory([1, 2], None, "x")], [], [1, 2]),
             "b": digest.Plan(["t"], [digest.TopStory([3], 2, "x")], [[1]], [3, 2])}
    chief.check_leads(plans, {})  # a context article or a short item isn't a lead
    with pytest.raises(digest.DigestError, match="article 3 leads in both b and c"):
        chief.check_leads(plans, {3: "c"})
    plans["b"].top.append(digest.TopStory([2], None, "x"))
    with pytest.raises(digest.DigestError, match="article 2 leads in both"):
        chief.check_leads(plans, {})


def test_leads_of_editions_already_written_this_week(setup):
    conn = setup
    conn.execute("UPDATE topics SET division = 'asds'")
    body = ("# Kop\n\nIntro.\n\n## Belangrijkste nieuws\n\n**[Titel](https://example.com/5).** Tekst met "
            "[een bron](https://example.com/6).\n\n## Kort\n\n- **[Kort](https://example.com/4)**: zin.")
    digest_id = conn.execute("INSERT INTO digests (topic_id, period_start, period_end, subject, body_md, body_html) "
                             "VALUES (2, 'x', 'y', 's', ?, 'h')", (body,)).lastrowid
    conn.executemany("INSERT INTO digest_articles (digest_id, article_id, position) VALUES (?, ?, ?)",
                     [(digest_id, 5, 1), (digest_id, 6, 2), (digest_id, 4, 3)])
    conn.commit()
    now = digest.datetime.now(digest.timezone.utc)
    assert chief.leading_elsewhere(conn, "asds", {1}, now) == {5: "space"}  # the title's link, not Kort
    assert chief.leading_elsewhere(conn, "asds", {1, 2}, now) == {}


def draft_with(body: str) -> digest.Draft:
    articles = [{"id": i, "url": f"https://example.com/{i}", "final_url": None, "full_text": "x"} for i in (1, 3)]
    d = digest.Draft(topic=TOPICS[0], now=digest.datetime.now(digest.timezone.utc), articles=articles)
    d.plan = digest.Plan(["t"], [digest.TopStory([1], None, "x")], [[3]], [1])
    d.headline, d.body = "Kop", body
    return d


def test_corrections_never_break_the_checks():
    body = edition(1, "x").partition("\n\n")[2]
    d = draft_with(body)
    assert chief.apply_corrections(d, [{"find": "Intro.", "replace": "Inleiding."}])
    assert d.body.startswith("Inleiding.") and d.notes["corrections"] == [{"find": "Intro.", "replace": "Inleiding."}]
    d = draft_with(body)
    assert not chief.apply_corrections(d, [{"find": FILLER, "replace": ""}])  # too short afterwards
    assert d.body == body and "too short" in d.notes["corrections_refused"]
    assert not chief.apply_corrections(d, [{"find": "[Kort]", "replace": "[Lang]"}])  # touches a link
    assert not chief.apply_corrections(d, [{"find": "niet in de tekst", "replace": "x"}])


def test_a_headline_must_be_short_plain_text():
    d = draft_with("x")
    assert not chief.apply_headline(d, "Kop")  # unchanged
    assert not chief.apply_headline(d, "Kop met [link](article:1)")
    assert chief.apply_headline(d, "# Nieuwe   kop\n")
    assert d.headline == "Nieuwe kop" and d.notes["headline_was"] == "Kop"


def test_prompts_render_for_the_division():
    plan_prompt = chief.render("chief_plan", "asds", max_sources="4")
    assert "Autonomous Systems & Decision Support" in plan_prompt and "{{" not in plan_prompt
    assert "at most one newsletter" in plan_prompt
    assert "{{" not in chief.render("chief_final", "asds")
