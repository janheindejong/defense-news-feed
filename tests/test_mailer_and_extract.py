import re
from types import SimpleNamespace
from datetime import date

import pytest

from app import extract, mailer
from app.topics import Topic
from tests.conftest import add_article, add_digest, add_recipient


def test_plain_text_is_readable():
    md = "# Kop\n\n## Kort\n\n- **[Titel](https://a.example/x)**: tekst. *(Bron)*"
    text = mailer.plain_text(md)
    assert text.startswith("Kop\n\nKort\n\n- Titel <https://a.example/x>: tekst. (Bron)")
    assert "afmelden" in text
    assert "**" not in text and "](" not in text


def test_build_message_has_anti_spam_headers(monkeypatch):
    monkeypatch.setenv("MAIL_FROM", "Digest <digest@example.com>")
    digest = {"subject": "Onderwerp", "body_md": "# Kop\n\ntekst", "body_html": "<p>tekst</p>"}
    message = mailer.build_message(digest, "lezer@example.com")
    assert message["To"] == "lezer@example.com"
    assert message["Date"]
    assert message["Message-ID"].endswith("@example.com>")
    assert message["List-Unsubscribe"] == "<mailto:digest@example.com?subject=Afmelden>"
    assert [p.get_content_type() for p in message.iter_parts()] == ["text/plain", "text/html"]


def test_build_message_requires_sender(monkeypatch):
    monkeypatch.delenv("MAIL_FROM", raising=False)
    with pytest.raises(mailer.MailConfigError, match="MAIL_FROM"):
        mailer.build_message({"subject": "s", "body_md": "m", "body_html": "h"}, "x@example.com")


EDITION = """Deze week draaide om drones.

## Belangrijkste nieuws

**Eerste verhaal**
[Drones troffen een schip](https://a.example/1), volgens AP. Ook werd
[een tweede schip geraakt](https://a.example/5).

> **Waarom mogelijk relevant:** Daarom.

**Tweede verhaal**
[Meer nieuws](https://a.example/2?x=1&y=2).

> **Waarom mogelijk relevant:** Kan ook
> daarom.

## Kort

- **[Kort item](https://a.example/3)**: een zin. *(Bron)*
- **[Nog een](https://a.example/4)**: nog een zin. *(Bron)*"""


def test_render_email_escapes_headline_and_shows_week():
    html = mailer.render_email(subject="S & P", title="Space Digest", headline="<script>",
                               period="26 okt – 1 nov 2026", body_md="Alleen een zin.", week=44)
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "Space Digest</span>" in html and "Week 44</span>" in html and "26 okt – 1 nov 2026" in html
    assert 'lang="nl"' in html and "Alleen een zin." in html


def test_email_lays_out_the_edition_like_the_reader():
    html = mailer.email_body(EDITION)
    assert html.count("Waarom mogelijk relevant</div>") == 2  # the quote became the labelled block
    assert "Kan ook daarom." in html  # a quote over two lines is one sentence
    assert ">01</td>" in html and ">02</td>" in html
    assert 'href="https://a.example/2?x=1&amp;y=2"' in html  # attribute safely escaped
    assert "Eerste verhaal" in html and "**" not in html and "&gt; " not in html
    first = html.split(">01</td>")[1].split(">02</td>")[0]
    assert ">Eerste verhaal</div>" in first  # the title is no link; the text links both articles
    assert 'href="https://a.example/1"' in first and 'href="https://a.example/5"' in first
    assert "volgens AP. Ook werd <a " in first  # the text's lines joined
    assert html.count('width="20"') == 2  # two short items with a bullet
    assert ">Belangrijkste nieuws</td>" in html and ">Kort</td>" in html
    assert all("style=" in tag for tag in re.findall(r"<a [^>]*>", html))  # every link carries inline styles
    assert 'style="margin:0 0 6px;' in html.split("Deze week")[0]  # the first paragraph is the lead


def test_email_shows_how_much_went_into_the_edition():
    numbers = {"scanned": 1281, "selected": 46, "read": 8, "sources": 425}
    html = mailer.render_email(subject="s", title="T", headline="K", period="p", body_md="Tekst.", stats=numbers)
    for value, label in (("1.281", "artikelen gescand"), ("46", "geselecteerd"), ("8", "volledig gelezen"),
                         ("425", "nieuwsbronnen")):
        assert f"{value}</div>" in html and f"{label}</div>" in html
    assert "gescand" not in mailer.render_email(subject="s", title="T", headline="K", period="p", body_md="Tekst.")


def test_email_handles_older_editions_and_quiet_weeks():
    older = "Intro.\n\n## Belangrijkste nieuws\n\n**[Oud](https://a.example).** Tekst. *Waarom relevant:* Reden."
    html = mailer.email_body(older)
    assert "Waarom relevant</div>" in html and "Reden." in html and ">01</td>" in html  # its own, older label
    quoted = "Intro.\n\n## Belangrijkste nieuws\n\n**[Oud](https://a.example).** Tekst.\n\n> **Waarom relevant:** Reden."
    html = mailer.email_body(quoted)
    assert "Waarom relevant</div>" in html and '<a href="https://a.example" style=' in html  # a linked title
    lead = "**Let op:** de lead is geen verhaal.\n\n## Kort\n\n- **[Een](https://a.example)**: zin."
    assert ">01</td>" not in mailer.email_body(lead)
    quiet = "Deze week waren er weinig relevante artikelen.\n\nDe artikelen:\n\n- [Een](https://a.example) *(S)*"
    html = mailer.email_body(quiet)
    assert "weinig relevante artikelen" in html and html.count('width="20"') == 1


@pytest.mark.parametrize(
    "status, error_type",
    [(429, extract.TemporaryError), (503, extract.TemporaryError),
     (403, extract.PermanentError), (404, extract.PermanentError)],
)
def test_classify_status(status, error_type):
    error = extract.classify_status(status, "https://site.example/a", "https://site.example/a")
    assert isinstance(error, error_type)
    assert error.final_url == "https://site.example/a"
    assert "site.example" in str(error)


PAGE_WITH_DATE = """<html><head><title>x</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@type": "NewsArticle",
"datePublished": "2026-08-07T10:32:17.000Z"}</script></head><body><p>Tekst</p></body></html>"""


def test_page_date_reads_the_markup():
    assert extract.page_date(PAGE_WITH_DATE, "https://example.com/a") == date(2026, 8, 7)


def test_page_date_missing():
    assert extract.page_date("<html><body><p>Geen datum</p></body></html>", "https://example.com/a") is None


@pytest.mark.parametrize(
    "feed, page, expected",
    [
        ("2026-11-05T10:02:56Z", date(2026, 8, 7), "2026-08-07T00:00:00Z"),  # old article reported as new
        ("2026-11-05T10:02:56Z", date(2026, 11, 3), "2026-11-05T10:02:56Z"),  # within tolerance
        ("2026-11-05T10:02:56Z", date(2026, 11, 7), "2026-11-05T10:02:56Z"),  # never moved forward
        ("2026-11-05T10:02:56Z", None, "2026-11-05T10:02:56Z"),
        (None, date(2026, 8, 7), "2026-08-07T00:00:00Z"),
        (None, None, None),
    ],
)
def test_corrected_date(feed, page, expected):
    assert extract.corrected_date(feed, page) == expected


class FakeSMTP:
    def __init__(self):
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send_message(self, message):
        self.sent.append(message["To"])


@pytest.fixture
def smtp(monkeypatch):
    fake = FakeSMTP()
    monkeypatch.setattr(mailer, "smtp_connection", lambda: fake)
    monkeypatch.setattr(mailer.topics, "load_topics", lambda: [
        Topic("autonomous-systems", "Autonomous Systems", "Autonomous Systems Digest"),
        Topic("space", "Space", "Space Digest"),
    ])
    monkeypatch.setenv("MAIL_FROM", "Digest <digest@example.com>")
    return fake


def test_each_topic_goes_only_to_its_subscribers(conn, smtp):
    add_recipient(conn, 1, 1)
    add_recipient(conn, 2, 1, 2)
    add_recipient(conn, 3, 2, active=False)
    as_digest, space_digest = add_digest(conn, topic_id=1), add_digest(conn, topic_id=2)

    stats = mailer.run(conn)

    assert sorted(smtp.sent) == ["r1@example.com", "r2@example.com", "r2@example.com"]
    assert stats["autonomous-systems"]["sent"] == 2 and stats["space"]["sent"] == 1
    sends = conn.execute("SELECT digest_id, recipient_id FROM sends ORDER BY 1, 2").fetchall()
    assert [tuple(r) for r in sends] == [(as_digest, 1), (as_digest, 2), (space_digest, 2)]
    assert {r[0] for r in conn.execute("SELECT status FROM digests")} == {"sent"}


def test_topic_option_and_test_send(conn, smtp):
    add_recipient(conn, 1, 1, 2)
    add_digest(conn, topic_id=1)
    add_digest(conn, topic_id=2)

    stats = mailer.run(conn, topic="space", to="me@example.com")

    assert smtp.sent == ["me@example.com"] and list(stats) == ["space"]
    assert conn.execute("SELECT count(*) FROM sends").fetchone()[0] == 0
    assert {r[0] for r in conn.execute("SELECT status FROM digests")} == {"draft"}


def test_drafts_are_sent_with_the_current_template(conn, smtp):
    add_recipient(conn, 1, 2)
    draft = add_digest(conn, topic_id=2)  # stored with old HTML: <p>h</p>
    mailer.run(conn, topic="space", to="me@example.com")
    html = conn.execute("SELECT body_html FROM digests WHERE id = ?", (draft,)).fetchone()[0]
    assert "<p>h</p>" not in html and "Space Digest</span>" in html and "Week 44</span>" in html and "Kop" in html
    assert "artikelen gescand</div>" in html  # the numbers are added too

    partly = add_digest(conn, topic_id=2)
    conn.execute("UPDATE digests SET status = 'sent' WHERE id = ?", (draft,))
    conn.execute("INSERT INTO sends (digest_id, recipient_id, status) VALUES (?, 1, 'sent')", (partly,))
    conn.commit()
    mailer.run(conn, topic="space", to="me@example.com")
    kept = conn.execute("SELECT body_html FROM digests WHERE id = ?", (partly,)).fetchone()[0]
    assert kept == "<p>h</p>"  # already reached someone: everyone gets the same email


def test_topics_whose_digest_failed_are_skipped(conn, smtp):
    add_recipient(conn, 1, 1, 2)
    add_digest(conn, topic_id=1)
    old_draft = add_digest(conn, topic_id=2)  # an older draft: this week's digest failed
    stats = mailer.run(conn, skip={"space"})
    assert smtp.sent == ["r1@example.com"]
    assert stats["space"] == {"sent": 0, "skipped": "digest failed"}
    assert conn.execute("SELECT sent_at FROM digests WHERE id = ?", (old_draft,)).fetchone()[0] is None


def test_topic_without_subscribers_stays_unsent(conn, smtp):
    add_recipient(conn, 1, 1)
    add_digest(conn, topic_id=2)
    stats = mailer.run(conn, topic="space")
    assert smtp.sent == [] and stats["space"]["note"] == "no active subscribers"


def test_email_links_count_clicks_when_the_reader_address_is_set(conn, monkeypatch):
    add_article(conn, 1, url="https://example.com/1")
    digest_id = add_digest(conn, topic_id=1)
    body = ("# Kop\n\nIntro.\n\n## Belangrijkste nieuws\n\n**[Een](https://example.com/1).** Tekst.\n\n"
            "## Kort\n\n- **[Elders](https://other.example/9)**: zin.")
    conn.execute("UPDATE digests SET body_md = ? WHERE id = ?", (body, digest_id))
    conn.execute("INSERT INTO digest_articles (digest_id, article_id, position) VALUES (?, 1, 1)", (digest_id,))
    conn.commit()
    digest = conn.execute("SELECT * FROM digests WHERE id = ?", (digest_id,)).fetchone()
    topic = SimpleNamespace(id=1, slug="autonomous-systems", subject="AS Digest")

    monkeypatch.delenv("READER_URL", raising=False)
    plain = mailer.refresh_html(conn, digest, topic)["body_html"]
    assert 'href="https://example.com/1"' in plain and "Lees online" not in plain

    monkeypatch.setenv("READER_URL", "http://203.0.113.5:8000/")
    tracked = mailer.refresh_html(conn, digest, topic)["body_html"]
    assert f'href="http://203.0.113.5:8000/lees/{digest_id}/1?bron=email"' in tracked
    assert 'href="https://other.example/9"' in tracked  # not an article of the edition
    assert f'href="http://203.0.113.5:8000/nieuwsfeeds/autonomous-systems/{digest_id}?bron=email"' in tracked
    assert "Lees online" in tracked
