"""Stage 6 (weekly): email the latest unsent digest, and send failure alerts.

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

from app.db import ROOT, utc_now

log = logging.getLogger(__name__)

TEMPLATE_PATH = ROOT / "app" / "templates" / "digest_email.html"


class MailConfigError(RuntimeError):
    pass


def run(conn: sqlite3.Connection, to: str | None = None, dry_run: bool = False) -> dict:
    digest = conn.execute(
        "SELECT id, subject, body_md, body_html FROM digests WHERE status = 'draft' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if digest is None:
        log.info("no unsent digest")
        return {"sent": 0}

    if dry_run:
        log.info("dry run: not sending digest #%d", digest["id"])
        return {"digest_id": digest["id"], "sent": 0, "dry_run": True}

    if to:
        # Test send: no sends rows, the digest stays a draft.
        with smtp_connection() as smtp:
            smtp.send_message(build_message(digest, to))
        log.info("test email for digest #%d sent to %s", digest["id"], to)
        return {"digest_id": digest["id"], "sent": 1, "test_to": to}

    recipients = conn.execute(
        """
        SELECT r.id, r.email FROM recipients r
        WHERE r.active = 1 AND r.id NOT IN (
            SELECT recipient_id FROM sends WHERE digest_id = ? AND status = 'sent')
        ORDER BY r.id
        """,
        (digest["id"],),
    ).fetchall()
    active = conn.execute("SELECT count(*) FROM recipients WHERE active = 1").fetchone()[0]
    if active == 0:
        log.warning("no active recipients; digest #%d stays unsent", digest["id"])
        return {"digest_id": digest["id"], "sent": 0, "note": "no active recipients"}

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
    else:
        raise RuntimeError(f"{stats['failed']} of {len(recipients)} emails failed; re-run to retry")
    return stats


def render_email(*, subject: str, headline: str, period: str, body_md: str) -> str:
    body = markdown.markdown(body_md, extensions=["extra", "sane_lists"])
    template = Template(TEMPLATE_PATH.read_text(encoding="utf-8"))
    return template.substitute(subject=escape(subject), headline=escape(headline), period=escape(period), body=body)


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
