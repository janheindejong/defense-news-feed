"""Stage 6 (weekly): email each topic's latest unsent digest to its subscribers,
and send failure alerts.

SMTP settings come from the environment (.env):
    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = SSL), SMTP_USER, SMTP_PASSWORD,
    MAIL_FROM, and optionally ADMIN_EMAIL for failure alerts.
Optional READER_URL, the reader site's public address (http://host:port): the
email then links each article through the site's /lees redirect, which counts
the click (app.events), and gets a "Lees online" link to the edition. Without
it, articles link straight to the publisher.

Each recipient gets their own email, so addresses aren't visible to each other.
The sends table records every attempt; a re-run only sends to recipients that
haven't received the digest yet.
"""

import html
import logging
import os
import re
import smtplib
import sqlite3
from email.message import EmailMessage
from datetime import datetime
from email.utils import formatdate, make_msgid, parseaddr
from string import Template

import markdown

from app import events, stats as edition_stats, topics
from app.db import ROOT, utc_now
from app.topics import Topic

log = logging.getLogger(__name__)

TEMPLATE_PATH = ROOT / "app" / "templates" / "digest_email.html"

# The email's look, as inline styles: email clients (Outlook above all) ignore
# most stylesheets, so every element carries its own. Colours follow the reader
# site (web/static/style.css).
FONT = "font-family:Segoe UI, Helvetica, Arial, sans-serif;"
INK, TEXT, MUTED, LINE, ACCENT, ACCENT_SOFT = "#0c1422", "#2c3545", "#5e6a7b", "#e4e7ec", "#2753c9", "#edf2fd"
STYLE = {
    "lead": f"margin:0 0 6px; {FONT} font-size:17px; line-height:26px; color:{INK};",
    "p": f"margin:0 0 14px; {FONT} font-size:15px; line-height:24px; color:{TEXT};",
    "label": f"{FONT} font-size:11px; line-height:16px; font-weight:700; letter-spacing:1.2px; "
             f"text-transform:uppercase; color:{MUTED};",
    "number": f"{FONT} font-size:13px; line-height:24px; font-weight:700; color:{ACCENT};",
    "title": f"{FONT} font-size:17px; line-height:24px; font-weight:700; color:{INK}; text-decoration:none;",
    "why": f"background:{ACCENT_SOFT}; border-left:3px solid {ACCENT}; padding:10px 14px;",
    "why_label": f"{FONT} font-size:11px; line-height:16px; font-weight:700; letter-spacing:1px; "
                 f"text-transform:uppercase; color:{ACCENT};",
    "why_text": f"margin:4px 0 0; {FONT} font-size:14px; line-height:22px; color:{INK};",
    "item": f"{FONT} font-size:14px; line-height:22px; color:{TEXT};",
    "bullet": f"width:6px; height:6px; background:{ACCENT}; font-size:0; line-height:0;",
    "a": f"color:{ACCENT}; text-decoration:none;",
    "strong_a": f"color:{INK}; text-decoration:none; font-weight:700;",
    "em": f"color:{MUTED};",
}
# A top story: a bold title that links its main source, then its text ("**[Title](url).** text").
# The editions of 24 Nov 2026 had a title without a link, followed by its text (TITLED_STORY).
TOP_STORY = re.compile(r"^\*\*\[(?P<title>[^\]]+)\]\((?P<url>[^)\s]+)\)\.?\*\*\.?\s*(?P<rest>.*)$", re.S)
TITLED_STORY = re.compile(r"^\*\*(?P<title>[^*\[\]\n]+?)[.:]?\*\*[.:]?\s*\n?(?P<rest>\S.*)$", re.S)
# The relevance line under a top story opens with a bold label ending in a colon,
# "**Waarom mogelijk relevant:**" (older editions: "**Waarom relevant:**"). The
# email shows the label the edition itself uses.
LABELLED = re.compile(r"^\*\*(?P<label>[^*:\n]{2,40}):\*\*\s*")
# Older editions put the line inside the story paragraph: "... *Waarom relevant:* ...".
INLINE_LABEL = re.compile(r"\*(?P<label>Waarom [^*:\n]{2,40}):\*")


class MailConfigError(RuntimeError):
    pass


def run(conn: sqlite3.Connection, topic: str | None = None, to: str | None = None, dry_run: bool = False,
        skip=()) -> dict:
    """Send each topic's latest draft. `skip`: slugs whose digest failed in this run,
    so their latest draft (if any) is an older one that mustn't go out now."""
    stats, failed = {}, 0
    for t in topics.active_topics(conn, only=topic):
        if t.slug in skip:
            log.warning("%s: digest failed in this run; not sending", t.slug)
            stats[t.slug] = {"sent": 0, "skipped": "digest failed"}
            continue
        stats[t.slug] = send_topic(conn, t, to=to, dry_run=dry_run)
        failed += stats[t.slug].get("failed", 0)
    if failed:
        raise RuntimeError(f"{failed} emails failed; re-run to retry ({stats})")
    return stats


def send_topic(conn: sqlite3.Connection, topic: Topic, to: str | None, dry_run: bool) -> dict:
    digest = conn.execute(
        """
        SELECT id, subject, body_md, body_html, period_start, period_end, articles_read, model_used, sent_at
        FROM digests
        WHERE topic_id = ? AND status = 'draft' ORDER BY id DESC LIMIT 1
        """,
        (topic.id,),
    ).fetchone()
    if digest is None:
        log.info("%s: no unsent digest", topic.slug)
        return {"sent": 0}

    if dry_run:
        log.info("%s: dry run: not sending digest #%d", topic.slug, digest["id"])
        return {"digest_id": digest["id"], "sent": 0, "dry_run": True}

    digest = refresh_html(conn, digest, topic)

    if to:
        # Test send: no sends rows, the digest stays a draft.
        with smtp_connection() as smtp:
            smtp.send_message(build_message(digest, to))
        log.info("%s: test email for digest #%d sent to %s", topic.slug, digest["id"], to)
        return {"digest_id": digest["id"], "sent": 1, "test_to": to}

    subscribers = """
        SELECT r.id, r.email FROM recipients r JOIN subscriptions sub ON sub.recipient_id = r.id
        WHERE r.active = 1 AND sub.topic_id = ?
    """
    if conn.execute(f"SELECT count(*) FROM ({subscribers})", (topic.id,)).fetchone()[0] == 0:
        log.warning("%s: no active subscribers; digest #%d stays unsent", topic.slug, digest["id"])
        return {"digest_id": digest["id"], "sent": 0, "note": "no active subscribers"}

    recipients = conn.execute(
        f"""
        {subscribers}
          AND r.id NOT IN (SELECT recipient_id FROM sends WHERE digest_id = ? AND status = 'sent')
        ORDER BY r.id
        """,
        (topic.id, digest["id"]),
    ).fetchall()

    stats = {"digest_id": digest["id"], "sent": 0, "failed": 0}
    with smtp_connection() as smtp:
        for recipient in recipients:
            try:
                smtp.send_message(build_message(digest, recipient["email"]))
                status, error = "sent", None
                stats["sent"] += 1
            except smtplib.SMTPException as e:
                status, error = "failed", str(e)
                stats["failed"] += 1
                log.warning("sending to %s failed: %s", recipient["email"], e)
            with conn:
                conn.execute(
                    """
                    INSERT INTO sends (digest_id, recipient_id, sent_at, status, error) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (digest_id, recipient_id)
                    DO UPDATE SET sent_at = excluded.sent_at, status = excluded.status, error = excluded.error
                    """,
                    (digest["id"], recipient["id"], utc_now(), status, error),
                )

    if stats["failed"] == 0:
        with conn:
            conn.execute("UPDATE digests SET status = 'sent' WHERE id = ?", (digest["id"],))
    return stats


def render_email(*, subject: str, title: str, headline: str, period: str, body_md: str,
                 week: int | None = None, stats: dict | None = None, online_url: str | None = None) -> str:
    """The digest as an HTML email, laid out like the reader site's edition page.

    title: the digest's name in the email header, e.g. 'Autonomous Systems Digest'.
    The body is the digest's Markdown (validated by app.digest, links already real
    URLs): a lead paragraph, "## Belangrijkste nieuws" with top stories
    (**[Title](url).** text, then "> **Waarom mogelijk relevant:** ..."), and "## Kort" with
    a list. email_body lays that out with tables and inline styles; anything else
    still renders, as plain styled paragraphs and lists. stats (app.stats) adds the
    strip with how much went into the edition, as on the reader site. online_url
    adds a "Lees online" link to the edition on the reader site.
    """
    template = Template(TEMPLATE_PATH.read_text(encoding="utf-8"))
    lead = next((b for b in body_md.split("\n\n") if b.strip() and not b.lstrip().startswith(("#", "-", ">"))), "")
    week_label = (f'<span style="font-weight:700; letter-spacing:1px; color:{ACCENT}; text-transform:uppercase;">'
                  f"Week {week}</span>&nbsp;&nbsp;&middot;&nbsp;&nbsp;") if week else ""
    online = (f'&nbsp;&nbsp;&middot;&nbsp;&nbsp;<a href="{html.escape(online_url, quote=True)}" '
              f'style="color:{ACCENT}; text-decoration:none; font-weight:600;">Lees online</a>') if online_url else ""
    return template.substitute(subject=escape(subject), title=escape(title), headline=escape(headline),
                               period=escape(period), week_label=week_label, online=online,
                               body=email_body(body_md),
                               stats=stats_strip(stats) if stats else "",
                               preheader=escape(plain_text(lead).split("\n\n--")[0].strip()[:150]))


def refresh_html(conn: sqlite3.Connection, digest: sqlite3.Row, topic: Topic) -> dict:
    """Render a draft's email again with the current template before sending it.

    The HTML is stored when the digest is written, so a draft from before a
    template change would otherwise go out (or be test-sent) in the old layout.
    A digest that already reached some recipients keeps its HTML, so everyone
    gets the same email. The new HTML is saved, so the admin preview matches.
    """
    digest = dict(digest)
    if digest["sent_at"]:
        return digest
    from app.digest import format_period  # app.digest imports this module

    start, end = (datetime.fromisoformat(digest[k].replace("Z", "+00:00")) for k in ("period_start", "period_end"))
    first_line, _, body = digest["body_md"].partition("\n")
    numbers = edition_stats.edition_stats(conn, topic.id, digest["period_start"], digest["period_end"],
                                          digest["articles_read"], digest["model_used"])
    reader = os.environ.get("READER_URL", "").strip().rstrip("/")
    online_url = None
    if reader:
        body = tracked_markdown(body, events.edition_links(conn, digest["id"]), digest["id"], reader)
        online_url = f"{reader}/nieuwsfeeds/{topic.slug}/{digest['id']}?bron=email"
    html_body = render_email(subject=digest["subject"], title=topic.subject, headline=first_line.removeprefix("# "),
                             period=format_period(start, end), body_md=body.strip(), week=end.isocalendar().week,
                             stats=numbers, online_url=online_url)
    if html_body != digest["body_html"]:
        with conn:
            conn.execute("UPDATE digests SET body_html = ? WHERE id = ?", (html_body, digest["id"]))
        log.info("%s: digest #%d re-rendered with the current email template", topic.slug, digest["id"])
    return digest | {"body_html": html_body}


MARKDOWN_LINK = re.compile(r"\]\((https?://[^)\s]+)\)")


def tracked_markdown(body_md: str, links: dict[str, int], digest_id: int, reader_url: str) -> str:
    """Point the edition's article links at the reader's /lees redirect, marked as coming from the email.

    links: {URL as written in the Markdown: article id} (app.events.edition_links). Other links stay as they are.
    """
    def swap(match: re.Match) -> str:
        article_id = links.get(match[1])
        return f"]({reader_url}/lees/{digest_id}/{article_id}?bron=email)" if article_id else match[0]
    return MARKDOWN_LINK.sub(swap, body_md)


def stats_strip(stats: dict) -> str:
    """Four numbers in a row, each above its label (like the reader's strip)."""
    cells = [(stats["scanned"], "artikelen gescand"), (stats["selected"], "geselecteerd"),
             (stats["read"], "volledig gelezen"), (stats["sources"], "nieuwsbronnen")]
    tds = "".join(
        f'<td width="25%" valign="top" style="padding:12px {0 if n == 3 else 10}px 12px {0 if n == 0 else 12}px;'
        f'{" border-left:1px solid " + LINE + ";" if n else ""}">'
        f'<div style="{FONT} font-size:20px; line-height:26px; font-weight:700; color:{INK};">'
        f"{edition_stats.number_nl(value)}</div>"
        f'<div style="{FONT} font-size:12px; line-height:16px; color:{MUTED};">{label}</div></td>'
        for n, (value, label) in enumerate(cells))
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="margin:24px 0 0; border-top:1px solid {LINE};">'  # the disclaimer's line closes it
            f"<tr>{tds}</tr></table>")


def inline(md: str, link_style: str = "a") -> str:
    """Markdown of one paragraph or list item as inline HTML, every tag styled."""
    html = markdown.markdown(md.strip(), extensions=["extra", "sane_lists"])
    html = re.sub(r"^<p>(.*)</p>$", r"\1", html.strip(), flags=re.S)
    html = re.sub(r"<strong><a ", f'<strong><a style="{STYLE["strong_a"]}" ', html)
    html = re.sub(r"<a (?!style=)", f'<a style="{STYLE[link_style]}" ', html)
    return html.replace("<em>", f'<em style="{STYLE["em"]}">')


def section_label(text: str) -> str:
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="margin:26px 0 14px;"><tr><td style="{STYLE["label"]} padding-bottom:8px; '
            f'border-bottom:1px solid {LINE};">{escape(text)}</td></tr></table>')


def top_story(number: int, title: str, url: str | None, text: str, why: tuple[str, str] | None) -> str:
    """url: the title's link (older editions), or None. why: the relevance line as (label, text), or None."""
    why_html = ""
    if why:
        label, why_text = why
        why_html = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
                    f'style="margin:12px 0 0;"><tr><td style="{STYLE["why"]}">'
                    f'<div style="{STYLE["why_label"]}">{escape(label)}</div>'
                    f'<p style="{STYLE["why_text"]}">{inline(why_text)}</p></td></tr></table>')
    if url:
        title_html = f'<a href="{html.escape(url, quote=True)}" style="{STYLE["title"]}">{inline(title, "strong_a")}</a>'
    else:
        title_html = f'<div style="{STYLE["title"]}">{inline(title)}</div>'
    border = f"border-top:1px solid {LINE}; " if number > 1 else ""
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'<tr><td width="34" valign="top" style="{border}padding:{18 if number > 1 else 2}px 0 18px; {STYLE["number"]}">'
            f'{number:02d}</td>'
            f'<td valign="top" style="{border}padding:{18 if number > 1 else 2}px 0 18px;">'
            f'{title_html}'
            f'<p style="{STYLE["p"]} margin:6px 0 0;">{inline(text)}</p>{why_html}</td></tr></table>')


def short_items(items: list[str]) -> str:
    rows = []
    for n, item in enumerate(items):
        border = f"border-top:1px solid {LINE}; " if n else ""
        pad = "10px 0" if n else "0 0 10px"
        rows.append(f'<tr><td width="20" valign="top" style="{border}padding:{pad};">'
                    f'<div style="{STYLE["bullet"]} margin-top:9px;">&nbsp;</div></td>'
                    f'<td valign="top" style="{border}padding:{pad}; {STYLE["item"]}">{inline(item)}</td></tr>')
    return ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            + "".join(rows) + "</table>")


def email_body(body_md: str) -> str:
    """The edition's Markdown as email HTML: see render_email."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", body_md.strip()) if b.strip()]
    out: list[str] = []
    first_paragraph, story, in_section = True, 0, False
    i = 0
    while i < len(blocks):
        block = blocks[i]
        titled = in_section and TITLED_STORY.match(block)  # the lead before the first section is no story
        if block.startswith("#"):
            out.append(section_label(block.lstrip("#").strip()))
            in_section = True
        elif block.startswith("- ") or block.startswith("* "):
            items = [m.strip() for m in re.split(r"^[-*] ", block, flags=re.M) if m.strip()]
            out.append(short_items([" ".join(line.strip() for line in item.splitlines()) for item in items]))
        elif block.startswith(">"):
            text = re.sub(r"^>\s?", "", block, flags=re.M)
            out.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
                       f'style="margin:0 0 14px;"><tr><td style="{STYLE["why"]}">'
                       f'<p style="{STYLE["why_text"]} margin:0;">{inline(text)}</p></td></tr></table>')
        elif match := TOP_STORY.match(block) or titled:
            story += 1
            why = None
            rest = match["rest"]
            inline_label = INLINE_LABEL.search(rest)  # older editions: in the paragraph
            if inline_label:
                why = (inline_label["label"], rest[inline_label.end():].strip())
                rest = rest[:inline_label.start()].strip()
            elif i + 1 < len(blocks) and blocks[i + 1].startswith(">"):
                quote = " ".join(re.sub(r"^>\s?", "", blocks[i + 1], flags=re.M).split())
                labelled = LABELLED.match(quote)
                if labelled:
                    why, i = (labelled["label"], quote[labelled.end():]), i + 1
            url = match.groupdict().get("url")
            out.append(top_story(story, match["title"].strip(), url, " ".join(rest.split()), why))
        else:
            style = STYLE["lead"] if first_paragraph and not out else STYLE["p"]
            out.append(f'<p style="{style}">{inline(block)}</p>')
        first_paragraph = False
        i += 1
    return "\n".join(out)


def build_message(digest: sqlite3.Row, to: str) -> EmailMessage:
    sender = setting("MAIL_FROM")
    sender_address = parseaddr(sender)[1]

    message = EmailMessage()
    message["Subject"] = digest["subject"]
    message["From"] = sender
    message["To"] = to
    # Missing Date/Message-ID headers and no unsubscribe option are common spam signals.
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=sender_address.split("@")[-1])
    message["List-Unsubscribe"] = f"<mailto:{sender_address}?subject=Afmelden>"
    message.set_content(plain_text(digest["body_md"]))
    message.add_alternative(digest["body_html"], subtype="html")
    return message


def plain_text(body_md: str) -> str:
    """Readable plain-text version of the Markdown digest, for the text/plain part."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 <\2>", body_md)  # links: text <URL>
    text = re.sub(r"^#+\s*", "", text, flags=re.M)                            # headings
    text = re.sub(r"\*\*([^*]+)\*\*|\*([^*]+)\*", lambda m: m.group(1) or m.group(2), text)  # bold/italic
    return text + "\n\n--\nAfmelden: beantwoord deze e-mail met 'afmelden'.\n"


def send_alert(job: str, error: str) -> None:
    """Best effort: email the admin that a run failed. Never raises."""
    admin = os.environ.get("ADMIN_EMAIL")
    if not admin:
        return
    try:
        message = EmailMessage()
        message["Subject"] = f"[defense-news] {job} run failed"
        message["From"] = setting("MAIL_FROM")
        message["To"] = admin
        message.set_content(f"The {job} run failed at {utc_now()}:\n\n{error}\n\nSee the runs table and logs.")
        with smtp_connection() as smtp:
            smtp.send_message(message)
    except Exception as e:  # an alert must never hide the original error
        log.warning("could not send failure alert: %s", e)


def smtp_connection() -> smtplib.SMTP:
    host, port = setting("SMTP_HOST"), int(os.environ.get("SMTP_PORT", "587"))
    smtp = smtplib.SMTP_SSL(host, port, timeout=30) if port == 465 else smtplib.SMTP(host, port, timeout=30)
    if port != 465:
        smtp.starttls()
    if os.environ.get("SMTP_USER"):
        smtp.login(os.environ["SMTP_USER"], setting("SMTP_PASSWORD"))
    return smtp


def setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise MailConfigError(f"{name} is not set; add it to .env")
    return value


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
