import pytest

from app import llm, topics, triage


def test_render_prompt_fills_placeholders_and_strips_comments(tmp_path, monkeypatch):
    (tmp_path / "demo.md").write_text("<!-- note for editors -->\nHello {{ name }}, see {{name}}.")
    monkeypatch.setattr(llm, "PROMPTS_DIR", tmp_path)
    assert llm.render_prompt("demo", name="TNO") == "Hello TNO, see TNO."


def test_render_prompt_fails_on_missing_value(tmp_path, monkeypatch):
    (tmp_path / "demo.md").write_text("{{context}} and {{period}}")
    monkeypatch.setattr(llm, "PROMPTS_DIR", tmp_path)
    with pytest.raises(ValueError, match="period"):
        llm.render_prompt("demo", context="x")


def test_shared_summary_prompt_renders():
    prompt = llm.render_prompt("article_summary")
    assert "{{" not in prompt and "<!--" not in prompt


ACTIVE = [t for t in topics.load_topics() if t.active]


@pytest.mark.parametrize("topic", ACTIVE, ids=lambda t: t.slug)
@pytest.mark.parametrize(
    "name, values",
    [("triage", {"today": "2 November 2026"}), ("rescore", {"today": "2 November 2026"}),
     ("digest", {"period": "26 okt – 1 nov 2026"})],
)
def test_real_topic_prompts_render(topic, name, values):
    """Catches a placeholder added to a prompt file without updating the code."""
    prompt = topic.render(name, **values)
    assert "{{" not in prompt and "<!--" not in prompt
    assert topic.context() in prompt


@pytest.mark.parametrize("topic", ACTIVE, ids=lambda t: t.slug)
def test_real_topic_tags_come_from_prompt(topic):
    tags = triage.parse_tags(topic.render("triage", today="2 November 2026"))
    assert tags and len(tags) == len(set(tags))


def test_prompts_know_the_topic_and_get_every_context_layer():
    for topic in ACTIVE:
        prompt = topic.render("triage", today="2 November 2026")
        assert f"**{topic.name}**" in prompt
        assert "## Who the readers are" in prompt and "## This topic" in prompt  # shared + own context
        if topic.division:
            assert "## This division" in prompt


@pytest.mark.parametrize("topic", ACTIVE, ids=lambda t: t.slug)
def test_first_and_second_look_share_the_scoring_rules_and_tags(topic):
    scoring = topic.render("scoring")
    first = topic.render("triage", today="2 November 2026")
    second = topic.render("rescore", today="2 November 2026")
    assert "# How to score" in scoring and scoring in first and scoring in second
    assert triage.parse_tags(first) == triage.parse_tags(second)
    assert "duplicate_of" in first and "duplicate_of" not in second


def test_one_triage_prompt_with_the_division_tags():
    for topic in ACTIVE:
        assert topic.prompt_path("triage") == llm.PROMPTS_DIR / "triage.md"
        if topic.division == "asds":
            assert topic.prompt_path("tags") == llm.CONFIG_DIR / "divisions" / "asds" / "tags.md"
            tags = triage.parse_tags(topic.render("triage", today="2 November 2026"))
            assert {"tevv", "netherlands", "ukraine", "counter-uas", "collaborative-autonomy"} <= set(tags)
            assert "cbrn" not in tags  # only the division's list, not the shared one too


def test_shared_tags_are_dss_wide():
    tags = triage.parse_tags(llm.read_markdown(llm.PROMPTS_DIR / "tags.md"))
    assert {"netherlands", "ukraine", "space", "electronic-warfare", "cbrn", "unmanned"} <= set(tags)


def test_shared_prompts_render_for_a_dss_wide_topic():
    topic = topics.Topic("dss", "Defensie", "Defensie")  # no division, no topic files: shared prompts only
    assert topic.prompt_path("triage") == llm.PROMPTS_DIR / "triage.md"
    tags = llm.read_markdown(topic.prompt_path("tags"))
    assert tags in topic.render("scoring")
    for name, values in [("triage", {"today": "2 November 2026"}), ("rescore", {"today": "2 November 2026"}),
                         ("digest", {"period": "26 okt – 1 nov 2026"})]:
        prompt = topic.render(name, **values)
        assert "{{" not in prompt and "<!--" not in prompt
        if name != "digest":
            assert "cbrn" in triage.parse_tags(prompt)
