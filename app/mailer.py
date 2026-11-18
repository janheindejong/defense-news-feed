"""Stage 6 (weekly): email each topic's latest unsent digest to its subscribers,
and send failure alerts.

SMTP settings come from the environment (.env):
    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = SSL), SMTP_USER, SMTP_PASSWORD,
    MAIL_FROM, and optionally ADMIN_EMAIL for failure alerts.

Each recipient gets their own email, so addresses aren't visible to each other.
The sends table records every attempt; a re-run only sends to recipients that
haven't received the digest yet.
"""

import logging
import os
import re
import smtplib
import sqlite3
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from string import Template

import markdown

from app import topics
from app.db import ROOT, utc_now
from app.topics import Topic

log = logging.getLogger(__name__)

TEMPLATE_PATH = ROOT / "app" / "templates" / "digest_email.html"


class MailConfigError(RuntimeError):
    pass


def run(conn: sqlite3.Connection, topic: str | None = None, to: str | None = None, dry_run: bool = False) -> dict:
    stats, failed = {}, 0
    for t in topics.active_topics(conn, only=topic):
        stats[t.slug] = send_topic(conn, t, to=to, dry_run=dry_run)
        failed += stats[t.slug].get("failed", 0)
    if failed:
        raise RuntimeError(f"{failed} emails failed; re-run to retry ({stats})")
    return stats


def send_topic(conn: sqlite3.Connection, topic: Topic, to: str | None, dry_run: bool) -> dict:
    digest = conn.execute(
        """
        SELECT id, subject, body_md, body_html FROM digests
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


def render_email(*, subject: str, title: str, headline: str, period: str, body_md: str) -> str:
    """title: the digest's name in the email header, e.g. 'Autonomous Systems Digest'."""
    body = markdown.markdown(body_md, extensions=["extra", "sane_lists"])
    template = Template(TEMPLATE_PATH.read_text(encoding="utf-8"))
    return template.substitute(subject=escape(subject), title=escape(title), headline=escape(headline),
                               period=escape(period), body=body)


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
