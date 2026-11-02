import pytest

from app import llm, triage


def test_render_prompt_fills_placeholders_and_strips_comments(tmp_path, monkeypatch):
    (tmp_path / "demo.md").write_text("<!-- note for editors -->\nHello {{ name }}, see {{name}}.")
    monkeypatch.setattr(llm, "PROMPTS_DIR", tmp_path)
    assert llm.render_prompt("demo", name="TNO") == "Hello TNO, see TNO."


def test_render_prompt_fails_on_missing_value(tmp_path, monkeypatch):
    (tmp_path / "demo.md").write_text("{{context}} and {{period}}")
    monkeypatch.setattr(llm, "PROMPTS_DIR", tmp_path)
    with pytest.raises(ValueError, match="period"):
        llm.render_prompt("demo", context="x")


@pytest.mark.parametrize(
    "name, values",
    [
        ("triage", {"context": "CONTEXT", "today": "2 November 2026"}),
        ("article_summary", {}),
        ("digest", {"context": "CONTEXT", "period": "26 okt – 1 nov 2026"}),
    ],
)
def test_real_prompts_render(name, values):
    """Catches a placeholder added to a prompt file without updating the code."""
    prompt = llm.render_prompt(name, **values)
    assert "{{" not in prompt and "<!--" not in prompt


def test_real_context_has_no_leftover_comments():
    assert "<!--" not in llm.load_context()


def test_triage_tags_come_from_prompt():
    tags = triage.parse_tags(llm.render_prompt("triage", context="x", today="2 November 2026"))
    assert {"tevv", "netherlands", "ukraine", "counter-uas"} <= set(tags)
    assert len(tags) == len(set(tags))
