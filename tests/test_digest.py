from datetime import datetime, timezone

import pytest

from app import digest
from tests.conftest import add_article

FILLER = "Dit is een zin met inhoud over drones en defensie. " * 12


def article(article_id, final_url=None):
    return {"id": article_id, "url": f"https://news.google.com/rss/articles/{article_id}", "final_url": final_url}


BY_ID = {1: article(1, "https://publisher.example/one"), 2: article(2)}


def test_validate_replaces_links_and_returns_order():
    text = f"# Kop van de week\n\n**[Twee](article:2).** {FILLER}\n\n- [Een](article:1) en [weer twee](article:2)"
    headline, body, used = digest.validate(text, BY_ID)
    assert headline == "Kop van de week"
    assert used == [2, 1]
    assert "](https://publisher.example/one)" in body
    assert "](https://news.google.com/rss/articles/2)" in body  # no final_url: falls back to url
    assert "article:" not in body


@pytest.mark.parametrize(
    "text, message",
    [
        (f"Kop zonder hekje\n\n[x](article:1) {FILLER}", "headline"),
        ("# Kop\n\n[x](article:1) te kort", "too short"),
        (f"# Kop\n\n[x](article:1) [y](https://elders.example) {FILLER}", "links"),
        (f"# Kop\n\n[x](article:1) zie https://elders.example {FILLER}", "links"),
        (f"# Kop\n\n[x](article:3) {FILLER}", "unknown article 3"),
        (f"# Kop\n\n{FILLER}", "doesn't link"),
    ],
)
def test_validate_rejects_bad_output(text, message):
    with pytest.raises(digest.DigestError, match=message):
        digest.validate(text, BY_ID)


@pytest.mark.parametrize(
    "start, end, expected",
    [
        (datetime(2026, 10, 26), datetime(2026, 11, 1), "26 okt – 1 nov 2026"),
        (datetime(2026, 12, 28), datetime(2027, 1, 3), "28 dec 2026 – 3 jan 2027"),
    ],
)
def test_format_period_is_dutch(start, end, expected):
    assert digest.format_period(start, end) == expected


def test_quiet_week_lists_articles():
    rows = [{"id": 1, "title": "Titel", "url": "https://x.example/1", "final_url": None, "source": "Bron"}]
    headline, body, used = digest.quiet_week(rows)
    assert headline == "Rustige week" and used == [1]
    assert "[Titel](https://x.example/1) *(Bron)*" in body


def add_digest(conn, status="draft"):
    digest_id = conn.execute(
        "INSERT INTO digests (period_start, period_end, subject, body_md, body_html, status) "
        "VALUES ('2026-10-26T00:00:00Z', '2026-11-01T00:00:00Z', 's', 'm', 'h', ?)",
        (status,),
    ).lastrowid
    conn.commit()
    return digest_id


NOW = datetime.now(timezone.utc)


def test_unsent_draft_is_replaced(conn):
    add_article(conn, 1, status="extracted")
    digest_id = add_digest(conn)
    conn.execute("INSERT INTO digest_articles VALUES (?, 1, 1)", (digest_id,))
    conn.commit()

    assert digest.already_sent_this_week(conn, NOW) is False
    assert conn.execute("SELECT count(*) FROM digests").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM digest_articles").fetchone()[0] == 0  # cascade


def test_partly_sent_digest_is_kept(conn):
    digest_id = add_digest(conn)
    conn.execute("INSERT INTO recipients (id, email) VALUES (1, 'a@example.com')")
    conn.execute("INSERT INTO sends (digest_id, recipient_id, status) VALUES (?, 1, 'sent')", (digest_id,))
    conn.commit()
    assert digest.already_sent_this_week(conn, NOW) is True
    assert conn.execute("SELECT count(*) FROM digests").fetchone()[0] == 1


def test_sent_digest_is_kept(conn):
    add_digest(conn, status="sent")
    assert digest.already_sent_this_week(conn, NOW) is True


def test_no_recent_digest(conn):
    assert digest.already_sent_this_week(conn, NOW) is False
