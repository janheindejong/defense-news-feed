"""The editor-in-chief (Opus): one per division, between the editors' steps in the digest stage.

The editors (app/digest.py) each see only their own topic. On Monday the
editor-in-chief sees all of a division's topics together, twice:

1. review_plans (config/prompts/chief_plan.md): after every editor planned, it
   returns the final plan of each topic. Rule: a story leads (is a top story)
   in at most one topic of the division. It also splits bundled top stories and
   swaps in stronger ones. Each plan is checked like the editor's own
   (digest.parse_plan), and the code checks that no article is a top story's
   source in two topics, or in a topic whose edition of this week was already
   written (a run with --topic). An answer that fails the checks is asked again;
   after ATTEMPTS failures the editors' own plans are used.
2. final_check (config/prompts/chief_final.md): after every editor wrote, it
   writes each edition's headline and corrects inconsistencies across the
   editions (find/replace in plain text, never in a link). The corrected
   edition is checked like a new one (Draft.check); if it fails, the edition
   keeps its text and only gets the new headline.

The editor-in-chief never fails a topic: when a call fails, the editors' plans
and headlines are used, and the run goes on. What it changed or noticed is
filed per edition in digests.chief_notes (JSON) and shown in the admin:
    plan_changes   [str]  how it changed the plan, and why
    headline_was   str    the editor's headline, when it wrote a new one
    corrections    [{"find", "replace"}]  corrections applied to the text
    notes          [str]  what it noticed about the edition
    error          str    why the editor-in-chief didn't review this edition
Its calls are filed with the division (topic_id NULL); app/costs.py shares
them out over the division's active topics.

The same story can be reported by different articles in two topics. The code
checks only shared article ids; the rest is the editor-in-chief's judgement.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta

from app import digest, events, llm, topics
from app.db import to_iso

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_HEADLINE_WORDS = 12  # the prompt asks for 8; a little slack before a headline is refused
TOP_SECTION = re.compile(r"^## (?!Kort\b).*?(?=^## Kort\b|\Z)", re.M | re.S)
TITLE_LINK = re.compile(r"^\*\*\[[^\]]*\]\(([^)\s]+)\)", re.M)


def groups(drafts: list[digest.Draft]) -> dict[str, list[digest.Draft]]:
    """The drafts the editor-in-chief reviews, per division: written by the editor (not a quiet week),
    of a topic with a division."""
    result: dict[str, list[digest.Draft]] = {}
    for d in drafts:
        if d.topic.division and d.plan is not None:
            result.setdefault(d.topic.division, []).append(d)
    return result


def render(name: str, division: str, **values: str) -> str:
    """The division's own chief_plan.md / chief_final.md, else the shared one, filled in."""
    own = topics.DIVISIONS_DIR / division / f"{name}.md"
    path = own if own.exists() else llm.PROMPTS_DIR / f"{name}.md"
    layers = [topics.SHARED_CONTEXT, topics.DIVISIONS_DIR / division / "context.md"]
    context = "\n\n".join(llm.read_markdown(p) for p in layers if p.exists())
    names = {d.slug: d.name for d in topics.load_divisions()}
    return llm.render_file(path, division=names.get(division, division), context=context, **values)


def focus(topic: topics.Topic) -> str:
    path = topic.dir / "context.md"
    return llm.read_markdown(path) if path.exists() else ""


def call(conn: sqlite3.Connection, stage: str, division: str, system: str, request: str, schema: dict, parse):
    """One Opus call with a JSON answer in schema, filed with the division; parse(data) checks it (DigestError)."""
    client = llm.client()

    def attempt():
        response = digest.ask(client, system, request, model=MODEL,
                              output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema}})
        llm.record_usage(conn, stage, getattr(response, "model", None) or MODEL, response.usage, division=division)
        if response.stop_reason != "end_turn":
            raise digest.DigestError(f"{stage} stop_reason {response.stop_reason}")
        try:
            data = json.loads(llm.response_text(response))
        except ValueError as e:
            raise digest.DigestError(f"{stage} answer isn't JSON: {e}") from e
        return parse(data)

    return digest.with_attempts(f"editor-in-chief ({stage})", attempt)


# --- 1. the plans ---------------------------------------------------------------------------------

def review_plans(conn: sqlite3.Connection, division: str, drafts: list[digest.Draft], now: datetime) -> dict:
    """Replace each draft's plan with the editor-in-chief's. Never raises: on failure the editors' plans stay."""
    by_slug = {d.topic.slug: d for d in drafts}
    elsewhere = leading_elsewhere(conn, division, {d.topic.id for d in drafts}, now)
    system = render("chief_plan", division, max_sources=str(digest.MAX_SOURCES))
    titles = {i: r["title"] for i in elsewhere
              for r in conn.execute("SELECT title FROM articles WHERE id = ?", (i,))}
    request = format_plan_request(drafts, elsewhere, titles)

    def parse(data) -> dict[str, tuple[digest.Plan, list[str]]]:
        plans = {}
        try:
            for item in data["editions"]:
                d = by_slug.get(item["slug"])
                if d is None:
                    continue
                plan = digest.parse_plan(json.dumps(
                    {k: item[k] for k in ("themes", "top_stories", "short_items")}), d.by_id)
                plans[d.topic.slug] = (plan, [str(c) for c in item.get("changes") or []])
        except (KeyError, TypeError) as e:
            raise digest.DigestError(f"plan review isn't in the schema: {e}") from e
        check_leads({slug: plan for slug, (plan, _) in plans.items()}, elsewhere)
        return plans

    try:
        plans = call(conn, "chief_plan", division, system, request,
                     plan_review_schema(drafts), parse)
    except Exception as e:
        log.warning("%s: editor-in-chief's plan review failed (%s); using the editors' plans", division, e)
        for d in drafts:
            d.notes["error"] = f"plan review failed: {e}"
        return {"error": f"{type(e).__name__}: {e}"}

    changed = []
    for slug, d in by_slug.items():
        if slug not in plans:
            d.notes["plan_changes"] = ["No plan returned; the editor's plan was kept."]
            continue
        d.plan, changes = plans[slug]
        d.notes["plan_changes"] = changes
        if changes:
            changed.append(slug)
    log.info("%s: editor-in-chief changed the plans of %s", division, ", ".join(changed) or "no topic")
    return {"changed": changed}


def check_leads(plans: dict[str, digest.Plan], elsewhere: dict[int, str]) -> None:
    """A story leads in at most one topic: no article is a top story's source in two topics,
    or in a topic whose edition of this week is already written."""
    leads: dict[int, str] = {}
    for slug, plan in plans.items():
        for story in plan.top:
            for i in story.sources:
                other = leads.get(i) or elsewhere.get(i)
                if other and other != slug:
                    raise digest.DigestError(f"article {i} leads in both {slug} and {other}")
                leads[i] = slug


def leading_elsewhere(conn: sqlite3.Connection, division: str, exclude: set[int], now: datetime) -> dict[int, str]:
    """{article id: topic slug} for the top stories' main sources of this week's editions of the division's
    other topics (written earlier, e.g. when the stage runs with --topic)."""
    since = to_iso(now - timedelta(days=digest.SAME_WEEK_DAYS))
    result: dict[int, str] = {}
    for t in topics.active_topics(conn):
        if t.division != division or t.id in exclude:
            continue
        row = conn.execute("SELECT id, body_md FROM digests WHERE topic_id = ? AND created_at >= ? "
                           "ORDER BY id DESC LIMIT 1", (t.id, since)).fetchone()
        if row is None:
            continue
        links = events.edition_links(conn, row["id"])
        for section in TOP_SECTION.findall(row["body_md"] or ""):
            for url in TITLE_LINK.findall(section):
                if url in links:
                    result[links[url]] = t.slug
    return result


def plan_review_schema(drafts: list[digest.Draft]) -> dict:
    ids = sorted({a["id"] for d in drafts for a in d.articles})
    plan = digest.plan_schema(ids)
    edition = {
        "type": "object",
        "properties": {"slug": {"type": "string", "enum": [d.topic.slug for d in drafts]},
                       **plan["properties"], "changes": {"type": "array", "items": {"type": "string"}}},
        "required": ["slug", *plan["required"], "changes"],
        "additionalProperties": False,
    }
    return {"type": "object", "properties": {"editions": {"type": "array", "items": edition}},
            "required": ["editions"], "additionalProperties": False}


def format_plan_request(drafts: list[digest.Draft], elsewhere: dict[int, str], titles: dict[int, str]) -> str:
    parts = []
    if elsewhere:
        lines = ["# Stories already leading elsewhere", ""]
        lines += [f"- in {slug}: [{i}] {titles.get(i, '')}" for i, slug in elsewhere.items()]
        parts.append("\n".join(lines))
    for d in drafts:
        by_id, plan = d.by_id, d.plan
        in_plan = set(plan.article_ids())
        lines = [f'<newsletter slug="{d.topic.slug}">', f"name: {d.topic.name}", "", "<focus>", focus(d.topic),
                 "</focus>", "", "## The editor's plan", "", "Themes:"]
        lines += [f"- {t}" for t in plan.themes] or ["- (none)"]
        for n, story in enumerate(plan.top, 1):
            lines += ["", f"Top story {n}. Angle: {story.angle}"]
            lines += [f"source {article_summary(by_id[i])}" for i in story.sources]
            if story.context:
                lines.append(f"context {article_summary(by_id[story.context])}")
        lines += ["", "Short items:"]
        lines += [f"- {article_line(by_id[i])}" for ids in plan.short for i in ids] or ["(none)"]
        lines += ["", "## The other candidates", ""]
        lines += [f"- {article_line(a)}" for a in d.articles if a["id"] not in in_plan] or ["(none)"]
        lines.append("</newsletter>")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def article_line(a) -> str:
    text = "full text" if a["full_text"] else "no full text"
    return f"[{a['id']}] {a['title']} ({a['source']}, score {a['relevance_score']}, {text})"


def article_summary(a) -> str:
    summary = a["summary"] or a["rss_summary"] or ""
    return f"{article_line(a)}\n  {summary.strip()}"


# --- 2. the editions ------------------------------------------------------------------------------

def final_check(conn: sqlite3.Connection, division: str, drafts: list[digest.Draft]) -> dict:
    """Give each draft the editor-in-chief's headline and corrections. Never raises."""
    by_slug = {d.topic.slug: d for d in drafts}
    system = render("chief_final", division)
    request = "\n\n".join(
        f'<newsletter slug="{d.topic.slug}">\nname: {d.topic.name}\n\n<focus>\n{focus(d.topic)}\n</focus>\n\n'
        f"<edition>\n# {d.headline}\n\n{d.body}\n</edition>\n</newsletter>" for d in drafts)

    def parse(data) -> list[dict]:
        try:
            return [item for item in data["editions"] if item["slug"] in by_slug]
        except (KeyError, TypeError) as e:
            raise digest.DigestError(f"final check isn't in the schema: {e}") from e

    try:
        items = call(conn, "chief_final", division, system, request, final_schema(drafts), parse)
    except Exception as e:
        log.warning("%s: editor-in-chief's final check failed (%s); editions keep their own headlines", division, e)
        for d in drafts:
            d.notes.setdefault("error", f"final check failed: {e}")
        return {"error": f"{type(e).__name__}: {e}"}

    result = {"headlines": 0, "corrected": []}
    for item in items:
        d = by_slug[item["slug"]]
        d.notes["notes"] = [str(n) for n in item.get("notes") or []]
        if apply_headline(d, item.get("headline", "")):
            result["headlines"] += 1
        if apply_corrections(d, item.get("corrections") or []):
            result["corrected"].append(d.topic.slug)
    return result


def apply_headline(d: digest.Draft, headline: str) -> bool:
    """The editor-in-chief's headline, if it is one line of plain text of reasonable length."""
    headline = " ".join(str(headline).strip().lstrip("#").split())
    if not headline or headline == d.headline:
        return False
    if len(headline.split()) > MAX_HEADLINE_WORDS or any(c in headline for c in "[]()*"):
        log.warning("%s: editor-in-chief's headline %r refused", d.topic.slug, headline)
        return False
    d.notes["headline_was"] = d.headline
    d.headline = headline
    return True


def apply_corrections(d: digest.Draft, corrections: list[dict]) -> bool:
    """Apply the corrections whose text occurs in the edition and that don't touch a link, then check
    the edition again; if it no longer passes, it keeps its own text."""
    body, applied = d.body, []
    for c in corrections:
        find, replace = str(c.get("find", "")), str(c.get("replace", ""))
        if not find or find == replace or find not in body:
            continue
        if any(mark in find + replace for mark in ("](", "article:", "[", "]")):
            log.warning("%s: correction %r touches a link; skipped", d.topic.slug, find)
            continue
        body = body.replace(find, replace)
        applied.append({"find": find, "replace": replace})
    if not applied:
        return False
    try:
        _, body, used = d.check(body)
    except digest.DigestError as e:
        log.warning("%s: corrected edition fails the check (%s); keeping the editor's text", d.topic.slug, e)
        d.notes["corrections_refused"] = str(e)
        return False
    d.body, d.used = body, used
    d.notes["corrections"] = applied
    return True


def final_schema(drafts: list[digest.Draft]) -> dict:
    correction = {"type": "object", "properties": {"find": {"type": "string"}, "replace": {"type": "string"}},
                  "required": ["find", "replace"], "additionalProperties": False}
    edition = {
        "type": "object",
        "properties": {"slug": {"type": "string", "enum": [d.topic.slug for d in drafts]},
                       "headline": {"type": "string"},
                       "corrections": {"type": "array", "items": correction},
                       "notes": {"type": "array", "items": {"type": "string"}}},
        "required": ["slug", "headline", "corrections", "notes"],
        "additionalProperties": False,
    }
    return {"type": "object", "properties": {"editions": {"type": "array", "items": edition}},
            "required": ["editions"], "additionalProperties": False}
