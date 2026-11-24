import json
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from tests.conftest import (add_article, add_digest, add_recipient, add_score, apply_schema, apply_telemetry_schema,
                            two_test_topics)
from web.admin import app as admin_module
from web import common
from web.admin import jobs
from app import stats
from web.reader.app import app as reader_app

HTMX = {"HX-Request": "true"}


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A database file with two topics and a few articles, used by both sites."""
    path = tmp_path / "news.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    apply_schema(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO sources (id, name, url) VALUES (1, 'Test feed', 'https://example.com/feed')")
    two_test_topics(conn)

    add_article(conn, 1, status="extracted", title="Selected drone story", full_text="SECRET FULL TEXT")
    add_score(conn, 1, topic_id=1, score=9, tags=("aerial", "ukraine"))
    add_article(conn, 2, status="rejected", title="Rejected story")
    add_score(conn, 2, topic_id=1, score=2, status="rejected")
    add_score(conn, 2, topic_id=2, score=3, status="rejected")
    add_article(conn, 3, status="extracted", title="Excluded story")
    add_score(conn, 3, topic_id=1, score=8, override="exclude")
    add_article(conn, 4, status="extracted", title="Space story")
    add_score(conn, 4, topic_id=2, score=7, tags=("launch",))
    conn.execute("UPDATE articles SET published_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'), "
                 "summary = 'A summary.'")
    conn.commit()

    telemetry = sqlite3.connect(tmp_path / "telemetry.db")
    apply_telemetry_schema(telemetry)
    telemetry.close()

    monkeypatch.setenv("DEFENSE_NEWS_DB", str(path))
    monkeypatch.setenv("ADMIN_PASSWORD", "secret")
    yield conn
    conn.close()


def stored_likes(tmp_db_conn) -> list[tuple]:
    path = common.db_path().with_name("telemetry.db")
    with sqlite3.connect(path) as telemetry:
        return telemetry.execute("SELECT article_id, topic_id, digest_id FROM likes").fetchall()


EDITION_BODY = """# Kop

Inleiding met [een link](https://example.com/1) in de tekst.

## Belangrijkste nieuws

**Drone story**
[Drones vlogen](https://example.com/1), en [elders ook](https://other.example/8).

> **Waarom mogelijk relevant:** Daarom.

## Kort

- **[Space story](https://example.com/4?a=1&b=2)**: een zin. *(Test feed)*
- **[Niet in de editie](https://other.example/9)**: een zin."""


def edition_with_likes(db, status="sent") -> int:
    """A sent edition of topic 1 with article 1 as top story and article 4 as short item."""
    db.execute("UPDATE articles SET url = 'https://example.com/4?a=1&b=2' WHERE id = 4")
    digest_id = add_digest(db, topic_id=1, status=status)
    db.execute("UPDATE digests SET body_md = ? WHERE id = ?", (EDITION_BODY, digest_id))
    db.executemany("INSERT INTO digest_articles (digest_id, article_id, position) VALUES (?, ?, ?)",
                   [(digest_id, 1, 1), (digest_id, 4, 2)])
    db.commit()
    return digest_id


@pytest.fixture
def admin(db):
    client = TestClient(admin_module.app)
    client.cookies.set(admin_module.SESSION_COOKIE, admin_module.session_token("secret"))
    return client


@pytest.fixture
def reader(db):
    return TestClient(reader_app)


# --- reader ----------------------------------------------------------------------

def test_reader_lists_all_scored_articles_without_full_text(reader, db):
    add_article(db, 6, status="new", title="Unscored story")
    db.commit()
    html = reader.get("/artikelen").text
    assert "Selected drone story" in html and "Space story" in html
    assert "Rejected story" in html and "Excluded story" in html
    assert "Unscored story" not in html                    # no active topic scored it yet
    assert "SECRET FULL TEXT" not in html
    assert "A summary." in html


def test_reader_can_narrow_the_list_to_selected_articles(reader):
    html = reader.get("/artikelen?verdict=selected").text
    assert "Selected drone story" in html and "Space story" in html
    assert "Rejected story" not in html and "Excluded story" not in html
    assert "Rejected story" in reader.get("/artikelen?verdict=rejected").text  # an admin-only value: ignored


def test_reader_shows_chosen_scores_first_and_the_others_when_opened(reader, db):
    add_score(db, 1, topic_id=2, score=4, status="rejected")
    db.commit()
    html = reader.get("/artikelen").text
    row = html.split("Selected drone story")[1].split("</tr>")[0]
    chosen, others = row.split('<span class="more-topics">')
    assert 'score-chip ok' in chosen and "Space" not in chosen
    assert "Space" in others and 'score-chip ok' not in others
    rejected = html.split("Rejected story")[1].split("</tr>")[0]
    shown, others = rejected.split('<span class="more-topics">')
    assert "score-chip" not in shown.split('class="topics">')[1]   # no newsletter chose it: none when closed
    assert "score-chip ok" not in others and "score-chip high" not in others  # plain chips, no colour


def test_reader_shows_the_feed_snippet_without_a_summary(reader, db):
    db.execute("UPDATE articles SET summary = NULL, rss_summary = 'Snippet about a USV.' WHERE id = 2")
    db.commit()
    html = reader.get("/artikelen?q=usv").text
    assert "Rejected story" in html and "Snippet about a <mark>USV</mark>." in html


def test_reader_filters_by_topic_tag_and_score(reader):
    assert "Space story" not in reader.get("/artikelen?topic=autonomous-systems").text
    html = reader.get("/artikelen?tag=launch").text
    assert "Space story" in html and "Selected drone story" not in html
    html = reader.get("/artikelen?min_score=8").text
    assert "Selected drone story" in html and "Space story" not in html
    html = reader.get("/artikelen?q=drone").text
    assert "Selected <mark>drone</mark> story" in html and "Space story" not in html


def test_reader_search_includes_summary_and_marks_matches(reader, db):
    db.execute("UPDATE articles SET summary = 'Trials with a <b>USV</b> swarm.' WHERE id = 4")
    db.commit()
    html = reader.get("/artikelen?q=usv").text
    assert "Space story" in html and "Selected drone story" not in html
    assert "Trials with a &lt;b&gt;<mark>USV</mark>&lt;/b&gt; swarm." in html


def test_reader_rows_show_tags_as_filter_links_and_a_view_switch(reader, db):
    html = reader.get("/artikelen").text
    assert 'class="chip tag" href="/artikelen?tag=aerial' in html and ">ukraine</a>" in html
    assert 'class="row-toggle" aria-expanded="false"' in html
    assert 'data-view="compact"' in html and 'data-view="full"' in html
    # With a topic chosen, a row shows only that topic's tags, so a tag link keeps finding the article.
    db.execute("UPDATE article_topics SET tags = '[\"launch\"]' WHERE article_id = 2 AND topic_id = 2")
    db.commit()
    html = reader.get("/artikelen?topic=space").text
    assert ">launch</a>" in html and ">aerial</a>" not in html


def test_highlight_escapes_and_ignores_case():
    assert common.highlight("A <USV> and a usv", "usv") == "A &lt;<mark>USV</mark>&gt; and a <mark>usv</mark>"
    assert common.highlight("x < y", "") == "x &lt; y"
    assert common.highlight(None, "a") == ""


def test_reader_articles_sort_on_their_columns(reader, db):
    """Sorted over all matching articles in the database; Relevantie is the best score in the filtered topics."""
    db.execute("INSERT INTO sources (id, name, url) VALUES (2, 'Alpha feed', 'https://alpha.example/feed')")
    add_article(db, 5, status="extracted", title="Newest story")
    db.execute("UPDATE articles SET source_id = 2, published_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = 5")
    add_score(db, 5, topic_id=2, score=6)

    def ids(query):
        html = reader.get("/artikelen" + query).text
        return [int(i) for i in re.findall(r'class="title-cell"><a href="https://example.com/(\d+)"', html)]

    assert ids("") == [5, 4, 3, 2, 1]                        # newest first; ties by id
    assert ids("?sort=score") == [1, 3, 4, 5, 2]
    assert ids("?sort=score&topic=space") == [4, 5, 2]       # the score in the chosen topic
    assert ids("?sort=score&verdict=selected") == [1, 4, 5]  # among the chosen verdicts
    assert ids("?sort=source&dir=asc") == [5, 1, 2, 3, 4]    # Alpha feed, then Test feed
    assert ids("?sort=title") == [3, 5, 2, 1, 4]
    assert ids("?sort=title&dir=desc") == [4, 1, 2, 5, 3]
    assert ids("?sort=clicks") == ids("?sort=status") == [5, 4, 3, 2, 1]  # admin-only columns: newest first
    html = reader.get("/artikelen?sort=score").text
    header = html.split('<table class="article-table">')[1].split("</tr>")[0]
    assert 'aria-sort="descending"' in header and "sort=score&amp;dir=asc" in header  # clicking again flips it
    assert 'name="sort" value="score"' in html                # the filters keep the order


def test_reader_partial_for_htmx(reader):
    response = reader.get("/artikelen?topic=space", headers={"HX-Request": "true", "HX-Target": "results"})
    assert "<html" not in response.text and "Space story" in response.text


def test_reader_hides_draft_editions(reader, db):
    draft = add_digest(db, topic_id=1, status="draft")
    sent = add_digest(db, topic_id=2, status="sent")
    assert reader.get(f"/nieuwsfeeds/autonomous-systems/{draft}").status_code == 404
    assert reader.get(f"/nieuwsfeeds/autonomous-systems/{sent}").status_code == 404  # other feed
    response = reader.get(f"/nieuwsfeeds/space/{sent}")
    assert response.status_code == 200 and "Kop" in response.text
    assert "nog geen editie verschenen" in reader.get("/nieuwsfeeds/autonomous-systems").text


def test_reader_feed_pages(reader, db):
    first = add_digest(db, topic_id=2, status="sent")
    second = add_digest(db, topic_id=2, status="sent")
    db.execute("UPDATE digests SET created_at = '2026-11-02T06:00:00Z' WHERE id = ?", (first,))
    db.commit()
    assert reader.get("/", follow_redirects=False).headers["location"] == "/nieuwsfeeds"
    overview = reader.get("/nieuwsfeeds").text
    assert 'href="/nieuwsfeeds/space"' in overview and "AI Nieuws Analist" in overview
    assert ">Overzicht<" not in overview
    assert 'class="section-label">Autonomous Systems &amp; Decision Support <span' in overview  # grouped per division
    feed = reader.get("/nieuwsfeeds/space").text
    assert f'href="/nieuwsfeeds/space/{second}" class="current"' in feed  # newest edition shown
    assert f'/nieuwsfeeds/space/{first}">Oudere editie' in feed
    assert reader.get("/nieuwsfeeds/nope").status_code == 404


def test_edition_shows_how_much_went_into_it(reader, db):
    """Scanned, read and news sites of the edition's period (26 Oct - 1 Nov), for this feed only."""
    edition = add_digest(db, topic_id=2, status="sent")
    gnews = "https://news.google.com/rss/articles/{}"
    add_article(db, 10, status="extracted", url=gnews.format(10), final_url="https://www.a.example/x", full_text="t")
    add_article(db, 11, status="rejected", url=gnews.format(11), title="Story - Defense News")
    add_article(db, 12, status="rejected", url="https://www.b.example/y")
    add_article(db, 13, status="rejected", url=gnews.format(13), title="Other story - defense news")
    for article_id in (10, 11, 12, 13):
        add_score(db, article_id, topic_id=2, status="selected" if article_id == 10 else "rejected")
    add_score(db, 1, topic_id=2, status="rejected")  # outside the period
    db.execute("UPDATE articles SET published_at = '2026-10-28T09:00:00Z' WHERE id >= 10")
    db.commit()

    def numbers():
        html = reader.get("/nieuwsfeeds/space").text
        return [html.split(f"<dt>{label}</dt><dd>")[1].split("<")[0]
                for label in ("artikelen gescand", "geselecteerd", "volledig gelezen", "nieuwsbronnen")]

    # A quiet week (no model) read nothing; news sites a.example, b.example and defense news.
    assert numbers() == ["4", "1", "0", "3"]
    db.execute("UPDATE digests SET model_used = 'm' WHERE id = ?", (edition,))
    db.commit()
    assert numbers()[2] == "1"  # estimated for an older edition: the selected article with a full text
    db.execute("UPDATE digests SET articles_read = 12 WHERE id = ?", (edition,))
    db.commit()
    assert numbers()[2] == "12"  # recorded by the digest stage


def test_legacy_read_takes_the_first_twenty_selected_then_counts_texts():
    rows = [{"wanted": 1, "status": "extracted" if i % 2 else "failed", "has_text": i % 2, "score": 30 - i,
             "override": None, "published_at": "2026-10-28", "url": f"https://x.example/{i}", "final_url": None}
            for i in range(30)]
    rows.append(dict(rows[0], score=0, override="include", has_text=1, status="extracted"))  # hand-included: first
    rows.append(dict(rows[1], score=99, url="https://x.example/2025/01/05/old"))  # dated before the period
    # First 20: the included one (text) and articles 0..18, of which the odd ones (9) have a text.
    assert stats.legacy_read(rows, "2026-10-26T00:00:00Z") == 10


def test_reader_menu_and_subscribe_button_are_at_the_top(reader, db):
    html = reader.get("/artikelen").text
    assert 'class="tabbar"' not in html  # nothing at the bottom: Safari on iPhone has its address bar there
    tabs = html.split('<nav class="phone-tabs"')[1].split("</nav>")[0]  # the menu on phones
    assert 'href="/artikelen" class="active"' in tabs and 'href="/nieuwsfeeds"' in tabs
    header = html.split('<header class="topbar">')[1].split("</header>")[0]
    assert 'hx-get="/abonneren"' in header and 'aria-label="Abonneren"' in header
    feed = reader.get("/nieuwsfeeds/space").text.split('<header class="topbar">')[1].split("</header>")[0]
    assert 'href="/abonneren?nieuwsfeed=space"' in feed  # this newsletter is ticked in the pop-up


def test_admin_has_no_phone_tabs(admin):
    assert "phone-tabs" not in admin.get("/").text


def test_number_nl():
    assert common.number_nl(1240) == "1.240" and common.number_nl(7) == "7"


def test_inactive_feed_is_hidden_but_its_editions_stay_reachable(reader, db):
    sent = add_digest(db, topic_id=1, status="sent")
    db.execute("UPDATE topics SET active = 0 WHERE id = 1")
    db.commit()
    assert 'href="/nieuwsfeeds/autonomous-systems"' not in reader.get("/nieuwsfeeds").text
    assert reader.get(f"/nieuwsfeeds/autonomous-systems/{sent}").status_code == 200


def test_feeds_and_topics_are_grouped_per_division(reader, admin, db):
    # Topic 1 is in asds (from the migration); topic 2 becomes a topic for all of DSS, listed last.
    db.execute("INSERT INTO divisions (slug, name, position) VALUES ('emo', 'Electromagnetics', 1)")
    db.execute("UPDATE topics SET division = NULL WHERE id = 2")
    db.execute("INSERT INTO topics (slug, name, subject, division) VALUES ('radar', 'Radar', 'Radar', 'emo')")
    db.commit()
    html = reader.get("/nieuwsfeeds").text
    order = [html.index(s) for s in ('class="section-label">Electromagnetics <span', "/nieuwsfeeds/radar",
                                     'class="section-label">Autonomous Systems &amp; Decision Support <span',
                                     "/nieuwsfeeds/autonomous-systems", 'class="section-label">Alle divisies <span', "/nieuwsfeeds/space")]
    assert order == sorted(order)
    topics_page = admin.get("/topics").text
    assert topics_page.index(">Electromagnetics<") < topics_page.index(">All of DSS<")


def test_subscribe_popup_lists_active_feeds_and_mails_the_choice(reader, db):
    assert 'hx-get="/abonneren"' in reader.get("/nieuwsfeeds").text
    assert 'hx-get="/abonneren?nieuwsfeed=space"' in reader.get("/nieuwsfeeds/space").text  # this feed ticked

    popup = reader.get("/abonneren?nieuwsfeed=space", headers=HTMX).text
    assert "<html" not in popup and 'data-to="janhein.dejong@tno.nl"' in popup
    assert 'value="Space" checked' in popup and 'value="Autonomous Systems" >' in popup
    db.execute("UPDATE topics SET active = 0 WHERE id = 1")
    db.commit()
    page = reader.get("/abonneren").text  # without htmx: a normal page
    assert "<html" in page and 'value="Space"' in page and 'value="Autonomous Systems"' not in page
    assert reader.post("/abonneren").status_code == 405


def test_old_digest_urls_redirect(reader, db):
    sent = add_digest(db, topic_id=2, status="sent")
    response = reader.get(f"/digests/{sent}", follow_redirects=False)
    assert response.status_code == 301 and response.headers["location"] == f"/nieuwsfeeds/space/{sent}"
    assert reader.get("/digests?topic=space", follow_redirects=False).headers["location"] == "/nieuwsfeeds/space"


def test_reader_has_no_writes_and_opens_read_only(reader, db):
    assert reader.post("/artikelen").status_code == 405
    from web import common
    conn = common.db.connect(common.db_path(), readonly=True)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM articles")
    conn.close()


# --- likes ------------------------------------------------------------------------

def test_edition_has_like_buttons_after_stories_and_items(reader, db):
    edition = edition_with_likes(db)
    html = reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}").text
    assert html.count('class="like"') == 2  # top story and the short item; not the lead, not an unknown link
    story = html.split("<strong>Drone story</strong>")[1].split("</p>")[0]
    assert f'<a href="/lees/{edition}/1">Drones vlogen</a>' in story  # links count clicks
    assert 'id="leuk-1"' in story  # the story's first link: its main article
    item = html.split("Space story")[1].split("</li>")[0]
    assert 'id="leuk-4"' in item and f'"editie": {edition}' in item
    assert '"waarde": "op"' in item and 'aria-pressed="false"' in item
    assert "like-count" not in item  # no likes yet


def test_liking_stores_it_counts_it_and_remembers_the_visitor(reader, db):
    edition = edition_with_likes(db)
    like = {"editie": edition, "artikel": 4, "waarde": "op"}
    response = reader.post("/leuk", data=like, headers=HTMX)
    assert response.status_code == 200
    assert 'aria-pressed="true"' in response.text and '"waarde": "geen"' in response.text  # pressing again withdraws
    assert '<span class="like-count" aria-hidden="true">1</span>' in response.text
    visitor = response.cookies.get("lezer")
    assert visitor and len(visitor) >= 16
    assert stored_likes(db) == [(4, 1, edition)]

    # Another browser likes it too: both see the total, only the first as their own like.
    other = TestClient(reader_app)
    assert 'like-count" aria-hidden="true">2</span>' in other.post("/leuk", data=like, headers=HTMX).text
    page = reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}").text.split('id="leuk-4"')[1].split("</span>\n</span>")[0]
    assert 'aria-pressed="true"' in page and ">2</span>" in page and "2 keer gegeven" in page

    reader.post("/leuk", data=like | {"waarde": "geen"}, headers=HTMX)
    assert len(stored_likes(db)) == 1
    page = reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}").text.split('id="leuk-4"')[1]
    assert 'aria-pressed="false"' in page.split("</button>")[0] and ">1</span>" in page.split("</button>")[0]
    assert reader.post("/leuk", data=like | {"waarde": "neer"}, headers=HTMX).status_code == 400


def test_liking_is_checked(reader, db):
    edition = edition_with_likes(db)
    like = {"editie": edition, "artikel": 1, "waarde": "op"}
    assert reader.post("/leuk", data=like).status_code == 403  # not from the page (no HX-Request)
    assert reader.post("/leuk", data=like | {"waarde": "super"}, headers=HTMX).status_code == 400
    assert reader.post("/leuk", data=like | {"artikel": 3}, headers=HTMX).status_code == 404  # not in it
    draft = edition_with_likes(db, status="draft")
    assert reader.post("/leuk", data=like | {"editie": draft}, headers=HTMX).status_code == 404
    reader.cookies.set("lezer", "bad cookie!")
    assert reader.post("/leuk", data=like, headers=HTMX).cookies.get("lezer") != "bad cookie!"
    assert stored_likes(db) == [(1, 1, edition)]


def test_without_telemetry_db_editions_show_without_buttons(reader, db):
    edition = edition_with_likes(db)
    common.db_path().with_name("telemetry.db").unlink()
    html = reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}").text
    assert "Drone story" in html and 'class="like"' not in html
    like = {"editie": edition, "artikel": 1, "waarde": "op"}
    assert reader.post("/leuk", data=like, headers=HTMX).status_code == 503


# --- admin -----------------------------------------------------------------------

def test_admin_requires_login(db):
    client = TestClient(admin_module.app)
    response = client.get("/articles?q=x", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login?next=%2Farticles%3Fq%3Dx"
    assert client.get("/", headers=HTMX).headers["HX-Redirect"] == "/login?next=%2F"
    client.cookies.set(admin_module.SESSION_COOKIE, "forged")
    assert client.get("/", follow_redirects=False).status_code == 303
    assert 'type="password"' in client.get("/login").text


def test_admin_login_with_password_only(db, monkeypatch):
    real_sleep = admin_module.asyncio.sleep
    monkeypatch.setattr(admin_module.asyncio, "sleep", lambda _: real_sleep(0))  # skip the 1 s penalty
    client = TestClient(admin_module.app)
    wrong = client.post("/login", data={"password": "nope", "next": "/feeds"}, headers=HTMX)
    assert "Wrong password" in wrong.text and admin_module.SESSION_COOKIE not in client.cookies
    ok = client.post("/login", data={"password": "secret", "next": "/feeds"}, headers=HTMX)
    assert ok.headers["HX-Redirect"] == "/feeds"
    assert client.get("/feeds", follow_redirects=False).status_code == 200
    evil = client.post("/login", data={"password": "secret", "next": "//evil.example"}, headers=HTMX)
    assert evil.headers["HX-Redirect"] == "/"
    assert client.post("/logout", headers=HTMX).headers["HX-Redirect"] == "/login"
    assert client.get("/feeds", follow_redirects=False).status_code == 303


def test_admin_refuses_without_configured_password(admin, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD")
    assert admin.get("/").status_code == 503
    assert admin.get("/login").status_code == 503


@pytest.mark.parametrize("url", ["/", "/articles", "/articles/1", "/topics", "/topics/autonomous-systems",
                                 "/feeds", "/telemetry", "/subscribers"])
def test_admin_pages_render(admin, url):
    assert admin.get(url).status_code == 200


def test_admin_shows_rejected_articles_and_full_text(admin):
    assert "Rejected story" in admin.get("/articles?verdict=rejected").text
    assert "SECRET FULL TEXT" in admin.get("/articles/1").text


def test_writes_need_htmx_header(admin):
    assert admin.post("/articles/2/override", data={"topic_id": 1, "value": "include"}).status_code == 403


def test_override_include_makes_article_selected(admin, db):
    response = admin.post("/articles/2/override", data={"topic_id": 1, "value": "include"}, headers=HTMX)
    assert response.status_code == 200 and "included by hand" in response.text
    assert db.execute("SELECT override FROM article_topics WHERE article_id = 2 AND topic_id = 1").fetchone()[0] == "include"
    assert db.execute("SELECT status FROM articles WHERE id = 2").fetchone()[0] == "selected"  # extract picks it up

    admin.post("/articles/2/override", data={"topic_id": 1, "value": "clear"}, headers=HTMX)
    assert db.execute("SELECT override FROM article_topics WHERE article_id = 2 AND topic_id = 1").fetchone()[0] is None


def test_override_unknown_topic_is_404(admin):
    assert admin.post("/articles/1/override", data={"topic_id": 2, "value": "include"}, headers=HTMX).status_code == 404


def test_add_subscriber_with_topics(admin, db):
    response = admin.post("/subscribers", data={"email": "new@example.com", "name": "New", "topic": ["2"]}, headers=HTMX)
    assert "Added new@example.com" in response.text
    row = db.execute("SELECT id FROM recipients WHERE email = 'new@example.com'").fetchone()
    assert [r[0] for r in db.execute("SELECT topic_id FROM subscriptions WHERE recipient_id = ?", (row[0],))] == [2]

    again = admin.post("/subscribers", data={"email": "NEW@example.com"}, headers=HTMX)
    assert "already on the list" in again.text
    assert "Not a valid" in admin.post("/subscribers", data={"email": "nope"}, headers=HTMX).text


def test_toggle_subscription_and_active(admin, db):
    add_recipient(db, 5, 1)
    admin.post("/subscribers/5", data={"field": "topic-2", "value": "1"}, headers=HTMX)
    admin.post("/subscribers/5", data={"field": "topic-1", "value": "0"}, headers=HTMX)
    admin.post("/subscribers/5", data={"field": "active", "value": "0"}, headers=HTMX)
    assert [r[0] for r in db.execute("SELECT topic_id FROM subscriptions WHERE recipient_id = 5")] == [2]
    assert db.execute("SELECT active FROM recipients WHERE id = 5").fetchone()[0] == 0
    assert admin.post("/subscribers/5", data={"field": "topic-99", "value": "1"}, headers=HTMX).status_code == 200
    assert db.execute("SELECT count(*) FROM subscriptions WHERE topic_id = 99").fetchone()[0] == 0


# --- jobs ------------------------------------------------------------------------

def test_test_send_goes_only_to_admin_email(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "me@example.com")
    assert jobs.pipeline_args("test-send", "space") == ["--stage", "email", "--topic", "space", "--to", "me@example.com"]
    monkeypatch.delenv("ADMIN_EMAIL")
    with pytest.raises(jobs.JobError, match="ADMIN_EMAIL"):
        jobs.pipeline_args("test-send", "space")


def test_no_job_emails_the_list():
    for job, topic in [("collect", None), ("dry-run", "space")]:
        args = jobs.pipeline_args(job, topic)
        assert args[0] != "weekly" or "--dry-run" in args
        assert "email" not in args
    with pytest.raises(jobs.JobError):
        jobs.pipeline_args("weekly")


def test_action_starts_job(admin, monkeypatch):
    started = []
    monkeypatch.setattr(jobs, "start", lambda job, topic=None: started.append((job, topic)) or
                        jobs.Started("admin-x.log", 1, jobs.LOG_DIR / "admin-x.log"))
    response = admin.post("/actions/dry-run", data={"topic": "space"}, headers=HTMX)
    assert response.status_code == 200 and started == [("dry-run", "space")]
    assert "Unknown topic" in admin.post("/actions/dry-run", data={"topic": "nope"}, headers=HTMX).text


def test_read_log_rejects_paths_outside_log_dir():
    with pytest.raises(FileNotFoundError):
        jobs.read_log("../.env")


def test_reader_explanation_page(reader, db):
    html = reader.get("/uitleg").text
    tabs = html.split('<nav class="phone-tabs"')[1].split("</nav>")[0]
    assert 'href="/uitleg" class="active"' in tabs
    for words in ("De secretaris", "De stagiair", "De redacteur", "Claude Haiku", "Claude Sonnet", "3 + 6"):
        assert words in html
    assert "digest" not in html.lower()  # the reader says "editie" and "nieuwsbrief"
    sent = add_digest(db, topic_id=1, status="sent")
    assert 'href="/uitleg"' in reader.get(f"/nieuwsfeeds/autonomous-systems/{sent}").text.split("<main>")[1]


def test_office_numbers_count_the_last_week(db):
    from web.reader.app import office_numbers
    numbers = office_numbers(db)
    assert set(numbers) == {"fetched", "selected", "summarized", "per_topic", "sources", "topics"}
    assert numbers["fetched"] >= numbers["selected"] >= 0


# --- feeds funnel ------------------------------------------------------------------

def funnel_data(db):
    """Source 1: the fixture's 4 articles (3 extracted), article 1 in a sent edition, article 4 in a draft,
    and an old article 5. Source 2: 5 failed downloads and 1 extracted."""
    sent = add_digest(db, topic_id=1, status="sent")
    draft = add_digest(db, topic_id=2)
    db.executemany("INSERT INTO digest_articles (digest_id, article_id, position) VALUES (?, ?, 1)",
                   [(sent, 1), (draft, 4)])
    add_article(db, 5, status="rejected")
    db.execute("UPDATE articles SET fetched_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-100 days') WHERE id = 5")
    db.execute("INSERT INTO sources (id, name, url) VALUES (2, 'Paywalled feed', 'https://paywall.example/feed')")
    for i in range(10, 16):
        add_article(db, i, status="failed" if i < 15 else "extracted")
    db.execute("UPDATE articles SET source_id = 2 WHERE id >= 10")
    db.commit()


def test_feed_funnel_counts_what_became_of_each_feeds_articles(db):
    funnel_data(db)
    feeds = {f["id"]: f for f in admin_module.feed_funnel(db, admin_module.iso_days_ago(28))}
    one, two = feeds[1], feeds[2]
    assert (one["fetched"], one["selected"], one["extracted"], one["failed"], one["in_edition"]) == (4, 3, 3, 0, 1)
    assert one["yield"] == 0.25 and not one["fail_warn"]  # the draft's article doesn't count
    assert two["fail_rate"] == 5 / 6 and two["fail_warn"] and two["in_edition"] == 0
    all_time = {f["id"]: f for f in admin_module.feed_funnel(db, None)}
    assert all_time[1]["fetched"] == 5  # the old article is only in "All"


def test_feeds_page_has_periods_and_sorts(admin, db):
    funnel_data(db)
    html = admin.get("/feeds?days=28&sort=fail_rate").text
    assert html.index("Paywalled feed") < html.index("Test feed")  # worst health first
    assert "83% failed" in html and 'aria-current="page">4 weeks' in html
    html = admin.get("/feeds?sort=in_edition").text
    assert html.index("Test feed") < html.index("Paywalled feed")
    assert admin.get("/feeds?days=7&sort=nonsense").status_code == 200  # unknown values fall back


def test_subscribers_page(admin):
    assert "<h1>Subscribers</h1>" in admin.get("/subscribers").text


# --- views and clicks (app.events) ---------------------------------------------------

def stored_events() -> list[dict]:
    """The filed views and clicks, oldest first, each with its kind."""
    with sqlite3.connect(common.db_path().with_name("telemetry.db")) as telemetry:
        telemetry.row_factory = sqlite3.Row
        views = [{**dict(r), "kind": "view"} for r in telemetry.execute("SELECT * FROM digest_views")]
        clicks = [{**dict(r), "kind": "click"} for r in telemetry.execute("SELECT * FROM article_clicks")]
    return sorted(views + clicks, key=lambda e: (e["at"], e["kind"] == "click", e["id"]))


def test_opening_an_edition_files_a_view_and_gives_a_cookie(reader, db):
    edition = edition_with_likes(db)
    first = reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}")
    assert first.cookies.get("lezer")
    reader.get(f"/nieuwsfeeds/autonomous-systems?bron=email")  # the latest edition, from the email's link
    views = stored_events()
    assert [(v["kind"], v["digest_id"], v["topic_id"], v["via"], v["new_visitor"]) for v in views] == \
        [("view", edition, 1, "site", 1), ("view", edition, 1, "email", 0)]
    assert views[0]["visitor"] == views[1]["visitor"] == first.cookies["lezer"]


def test_bots_and_opted_out_browsers_are_not_counted(reader, db):
    edition = edition_with_likes(db)
    reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}", headers={"User-Agent": "Googlebot/2.1"})
    assert "telt niet mee" in reader.get("/niet-meetellen").text
    reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}")
    reader.get(f"/lees/{edition}/1")
    assert stored_events() == []
    assert "telt weer mee" in reader.get("/niet-meetellen?uit=1").text
    reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}")
    assert len(stored_events()) == 1


def test_article_links_go_through_the_click_redirect(reader, db):
    edition = edition_with_likes(db)
    html = reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}").text
    assert f'href="/lees/{edition}/4"' in html and 'href="https://example.com/4' not in html
    assert 'href="https://other.example/9"' in html  # not an article of the edition: left alone

    response = reader.get(f"/lees/{edition}/4?bron=email", follow_redirects=False)
    assert response.status_code == 302 and response.headers["location"] == "https://example.com/4?a=1&b=2"
    click = stored_events()[-1]
    assert (click["kind"], click["article_id"], click["position"], click["via"]) == ("click", 4, 2, "email")
    assert reader.get(f"/lees/{edition}/2", follow_redirects=False).status_code == 404  # not in the edition


def test_a_test_sends_links_redirect_without_counting(reader, db):
    draft = edition_with_likes(db, status="draft")
    response = reader.get(f"/lees/{draft}/1", follow_redirects=False)
    assert response.status_code == 302 and stored_events() == []


def stored_page_views() -> list[tuple]:
    with sqlite3.connect(common.db_path().with_name("telemetry.db")) as telemetry:
        return telemetry.execute("SELECT page, visitor, new_visitor FROM page_views ORDER BY id").fetchall()


def test_the_readers_own_pages_file_a_page_view(reader, db):
    first = reader.get("/nieuwsfeeds")
    reader.get("/artikelen")
    reader.get("/artikelen?q=drone", headers={**HTMX, "HX-Target": "results"})  # a filter: not a page view
    reader.get("/uitleg")
    reader.get("/uitleg", headers={"User-Agent": "Googlebot/2.1"})
    visitor = first.cookies["lezer"]
    assert stored_page_views() == [("nieuwsbrieven", visitor, 1), ("artikelen", visitor, 0), ("uitleg", visitor, 0)]
    assert stored_events() == []  # no edition was opened
    reader.get("/niet-meetellen")
    reader.get("/uitleg")
    assert len(stored_page_views()) == 3


def test_telemetry_has_a_pages_section(admin, reader, db):
    reader.get("/uitleg")
    reader.get("/uitleg")  # a reload the same day: one view
    reader.get("/artikelen")
    section = admin.get("/telemetry").text.split("Pages</h2>")[1].split("</table>")[0]
    rows = {name: re.findall(r'<td class="num[^"]*">(\d+)</td>', row)
            for name, row in re.findall(r"<tr><td>(\w+) <span.*?</span></td>(.*?)</tr>", section, re.S)}
    assert rows == {"Nieuwsbrieven": ["0"] * 4, "Artikelen": ["1"] * 4, "Uitleg": ["1"] * 4}


# --- telemetry ------------------------------------------------------------------------

def telemetry_data(db, reader):
    """A sent edition of topic 1 with a subscriber, two filed calls, and a view and a click on the site."""
    edition = edition_with_likes(db)
    add_recipient(db, 1, 1)
    db.executemany(
        "INSERT INTO llm_calls (called_at, stage, topic_id, article_id, model, input_tokens, output_tokens) "
        "VALUES (strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'), ?, ?, ?, 'claude-sonnet-5-5', ?, 0)",
        [("digest_write", 1, None, 1_000_000), ("summarize", None, 1, 500_000)],
    )
    db.commit()
    reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}")
    reader.get(f"/lees/{edition}/1", follow_redirects=False)
    return edition


def test_telemetry_sets_cost_against_reach(admin, reader, db):
    telemetry_data(db, reader)
    html = admin.get("/telemetry").text
    # $2 for the write call, plus the summary ($1) of article 1, which only topic 1 selected
    assert "$3.00" in html and "Autonomous Systems" in html
    assert html.count("$3.00") >= 4  # the card, the topic row, its per edition and per view and per click
    assert 'class="trend"' in html and admin.get("/telemetry?days=0").status_code == 200


def test_topic_page_shows_its_editions_with_reach_and_cost(admin, reader, db):
    edition = telemetry_data(db, reader)
    html = admin.get("/topics/autonomous-systems").text
    assert "Reach and cost" in html and f'href="/digests/{edition}"' in html
    assert "Editor $2.00" in html and "Intern, summaries (share) $1.00" in html
    assert "<dt>Unique visitors</dt><dd>1</dd>" in html
    assert 'aria-label="Views, clicks and unique visitors per week"' in html and "Unique visitors 1" in html


def test_telemetry_splits_cost_over_intern_and_editor_and_charts_visitors(admin, reader, db):
    telemetry_data(db, reader)  # a $2 write call (editor) and a $1 summary (intern), yesterday
    html = admin.get("/telemetry").text
    costs_section = html.split("Costs</h2>")[1].split("Traffic</h2>")[0]
    assert re.findall(r"<dd>(\$[\d.]+)</dd>", costs_section) == ["$1.00", "$2.00", "$0.00"]  # intern, editor, chief
    assert re.findall(r"(\$[\d.]+) last 7 days", costs_section) == ["$1.00", "$2.00", "$0.00"]
    assert "Intern $1.00, Editor $2.00, Editor-in-chief $0.00" in costs_section  # the week's tooltip
    traffic = html.split("Traffic</h2>")[1].split("Per topic</h2>")[0]
    assert "Unique visitors 1, Page views 0, Digest views 1, Clicks 1" in traffic
    assert "<dd>1</dd><p class=\"small muted\">$3.00 each · 1 visitors</p>" in html  # the Views tile
    per_topic = html.split("Per topic</h2>")[1].split("Per feed</h2>")[0]
    assert '<h3 class="chart-title">Visitors per week</h3>' in per_topic and "Autonomous Systems 1" in per_topic
    assert '<h3 class="chart-title">Cost per week</h3>' in per_topic
    assert per_topic.count('class="legend') == 1  # the two charts share one legend
    assert per_topic.index("chart-pair") < per_topic.index("<table>")  # the charts above the table
    assert "Autonomous Systems $3.00" in per_topic  # yesterday's write call and summary, both topic 1's


def test_list_pages_show_views_clicks_and_likes(admin, reader, db):
    edition = telemetry_data(db, reader)  # a view of the edition and a click on article 1
    reader.post("/leuk", data={"editie": edition, "artikel": 1, "waarde": "op"}, headers=HTMX)

    article = admin.get("/articles?days=all").text.split("Selected drone story")[1].split("</tr>")[0]
    assert re.findall(r'<td class="num">(\d*)</td>', article) == ["1", "1"]  # clicks, likes: no views per article
    topic_page = admin.get("/topics/autonomous-systems").text.split("Digests</h2>")[1]
    digest = topic_page.split(f'<a class="row-title" href="/digests/{edition}">')[1].split("</tr>")[0]
    assert re.findall(r'<td class="num">(\d+)</td>', digest)[-3:] == ["1", "1", "1"]  # views, clicks, likes
    topic = admin.get("/topics").text.split('href="/topics/autonomous-systems"')[1].split("</tr>")[0]
    # visitors, views, clicks and likes, all time and in the last 7 days: the edition's view rolls up
    assert re.findall(r'<td class="num[^"]*">(\d+)</td>', topic) == ["1"] * 8
    feed = admin.get("/feeds?days=0&sort=clicks").text.split("Test feed")[1].split("</tr>")[0]
    assert '<td class="num">1</td>\n    <td class="num">1</td>' in feed


def test_topic_page_lists_its_digests_without_the_config(admin, db):
    sent, draft = add_digest(db, topic_id=1, status="sent"), add_digest(db, topic_id=1)
    add_digest(db, topic_id=2)
    html = admin.get("/topics/autonomous-systems").text
    assert f'href="/digests/{sent}"' in html and f'href="/digests/{draft}"' in html and "Week 44" in html
    assert html.count('<a class="row-title" href="/digests/') == 2  # not the other topic's
    assert "Triage prompt" not in html and "context.md" not in html
    assert f'href="/topics/autonomous-systems"' in admin.get(f"/digests/{sent}").text  # back to its topic


def test_topics_page_has_a_table_per_division(admin, db):
    division = db.execute("SELECT slug, name FROM divisions LIMIT 1").fetchone()
    db.execute("UPDATE topics SET division = ? WHERE id = 1", (division["slug"],))
    db.execute("UPDATE topics SET division = NULL WHERE id = 2")
    db.commit()
    html = admin.get("/topics").text
    # a table per division, and the total over all topics in a table of its own
    assert html.count("<table>") == 3 and html.count('class="section-label"') == 3
    assert html.index("All topics") > html.index('href="/topics/autonomous-systems"')
    heading = html.index(f'<h2 class="section-label">{division["name"]}'.replace("&", "&amp;"))
    assert heading < html.index('href="/topics/autonomous-systems"')


def test_telemetry_has_a_per_feed_section(admin, reader, db):
    edition = telemetry_data(db, reader)  # articles 1 and 4 of "Test feed" in the edition, a click on 1
    reader.post("/leuk", data={"editie": edition, "artikel": 1, "waarde": "op"}, headers=HTMX)
    html = admin.get("/telemetry").text
    section = html.split("Per feed</h2>")[1].split("</table>")[0]
    row = section.split("Test feed")[1].split("</tr>")[0]
    assert re.findall(r'<td class="num">([\d.%–]+)</td>', row) == ["4", "2", "50.0%", "1", "1", "0.5"]


def test_articles_sort_over_all_pages(admin, reader, db, monkeypatch):
    monkeypatch.setattr(common, "PAGE_SIZE", 2)
    edition = telemetry_data(db, reader)  # a click on article 1
    reader.post("/leuk", data={"editie": edition, "artikel": 4, "waarde": "op"}, headers=HTMX)
    db.execute("UPDATE articles SET published_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-' || id || ' hours')")
    db.commit()

    def ids(url):
        return [int(i) for i in re.findall(r'class="row-title" href="/articles/(\d+)"', admin.get(url).text)]

    assert ids("/articles?days=all") == [1, 2]                         # newest first
    assert ids("/articles?days=all&sort=likes") == [4, 3]              # 4 (liked) was on page 2; ties by id
    assert ids("/articles?days=all&sort=clicks") == [1, 4]
    assert ids("/articles?days=all&sort=date&dir=asc") == [4, 3]
    assert ids("/articles?days=all&sort=title") == [3, 2]              # "Excluded story", "Rejected story"
    html = admin.get("/articles?days=all&sort=likes").text
    assert "sort=likes" in html.split('class="pager"')[1]              # the next page keeps the order
    assert 'aria-sort="descending"' in html and "<th data-nosort>Topics (score)</th>" in html
    assert ids("/articles?days=all&sort=nonsense") == [1, 2]


def test_a_partly_sent_edition_is_an_edition(reader, db):
    """One subscriber got it (another send failed): readers see it and can like it."""
    add_recipient(db, 1, 1)
    edition = edition_with_likes(db, status="draft")
    db.execute("INSERT INTO sends (digest_id, recipient_id, status) VALUES (?, 1, 'sent')", (edition,))
    db.commit()
    assert reader.get(f"/nieuwsfeeds/autonomous-systems/{edition}").status_code == 200
    response = reader.post("/leuk", data={"editie": edition, "artikel": 4, "waarde": "op"}, headers=HTMX)
    assert response.status_code == 200


def test_digest_page_shows_what_the_editor_in_chief_did(admin, db):
    reviewed, plain = add_digest(db), add_digest(db)
    notes = {"plan_changes": ["DELTA moved to Kort: it leads in C2."], "headline_was": "Oude kop",
             "corrections": [{"find": "Kenya", "replace": "Kenia"}], "notes": ["Zwakke relevantieregel."]}
    db.execute("UPDATE digests SET chief_notes = ? WHERE id = ?", (json.dumps(notes), reviewed))
    db.commit()
    html = admin.get(f"/digests/{reviewed}").text.split("Editor-in-chief</h2>")[1].split("Articles used")[0]
    for text in ("DELTA moved to Kort", "<s>Oude kop</s>", "<s>Kenya</s> → Kenia", "Zwakke relevantieregel."):
        assert text in html
    assert "Not reviewed by the editor-in-chief" in admin.get(f"/digests/{plain}").text
