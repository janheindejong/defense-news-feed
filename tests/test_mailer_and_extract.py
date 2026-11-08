from datetime import date

import pytest

from app import extract, mailer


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


def test_render_email_escapes_headline_and_renders_markdown():
    html = mailer.render_email(subject="S & P", headline="<script>", period="26 okt – 1 nov 2026",
                               body_md="**[Titel](https://a.example)**")
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert '<a href="https://a.example">Titel</a>' in html
    assert 'lang="nl"' in html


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
