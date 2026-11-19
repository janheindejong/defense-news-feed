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
    [("triage", {"today": "2 November 2026"}), ("digest", {"period": "26 okt – 1 nov 2026"})],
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


def test_autonomy_topics_use_the_division_triage_prompt():
    for topic in ACTIVE:
        if topic.division == "asds" and not (topic.dir / "triage.md").exists():
            assert topic.prompt_path("triage") == llm.CONFIG_DIR / "divisions" / "asds" / "triage.md"


def test_shared_tags_are_dss_wide():
    tags = triage.parse_tags(llm.read_markdown(llm.PROMPTS_DIR / "triage.md"))
    assert {"netherlands", "ukraine", "space", "electronic-warfare", "cbrn", "unmanned"} <= set(tags)


def test_division_tags():
    tags = triage.parse_tags(llm.read_markdown(llm.CONFIG_DIR / "divisions" / "asds" / "triage.md"))
    assert {"tevv", "netherlands", "ukraine", "counter-uas", "space"} <= set(tags)


def test_shared_prompts_render_for_a_dss_wide_topic():
    topic = topics.Topic("dss", "Defensie", "Defensie")  # no division, no topic files: shared prompts only
    assert topic.prompt_path("triage") == llm.PROMPTS_DIR / "triage.md"
    for name, values in [("triage", {"today": "2 November 2026"}), ("digest", {"period": "26 okt – 1 nov 2026"})]:
        prompt = llm.render_file(topic.prompt_path(name), context=llm.read_markdown(topics.SHARED_CONTEXT),
                                 topic=topic.name, **values)
        assert "{{" not in prompt and "<!--" not in prompt
