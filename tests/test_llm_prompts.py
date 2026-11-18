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


def test_shared_prompts_are_used_and_know_the_feed():
    for topic in ACTIVE:
        if not (topic.dir / "triage.md").exists():
            assert topic.prompt_path("triage") == llm.PROMPTS_DIR / "triage.md"
        prompt = topic.render("triage", today="2 November 2026")
        assert f"**{topic.name}** feed" in prompt
        assert "## This feed" in prompt and "## Who the readers are" in prompt  # shared + own context


def test_shared_tags():
    tags = triage.parse_tags(llm.read_markdown(llm.PROMPTS_DIR / "triage.md"))
    assert {"tevv", "netherlands", "ukraine", "counter-uas", "space"} <= set(tags)
