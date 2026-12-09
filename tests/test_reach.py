import pytest

from app import costs, reach
from tests.conftest import ROOT, add_digest

PRICES = {"haiku": costs.Price(input=1.0, output=0.0, cache_read=0.0, cache_write=0.0)}


@pytest.fixture
def v(conn):
    """conn with an empty telemetry.db attached, as the admin does (app.db.attach_telemetry)."""
    conn.execute("ATTACH DATABASE ':memory:' AS telemetry")
    for path in sorted((ROOT / "db" / "telemetry").glob("[0-9][0-9][0-9]_*.sql")):
        sql = path.read_text(encoding="utf-8")
        sql = sql.replace("CREATE TABLE ", "CREATE TABLE telemetry.").replace("CREATE INDEX idx", "CREATE INDEX telemetry.idx")
        conn.executescript(sql.replace("PRAGMA user_version", "PRAGMA telemetry.user_version"))
    return conn


def event(conn, kind, visitor, at, *, digest_id=1, topic_id=1, article_id=None, new_visitor=0, via="site"):
    """A view (digest_views) or a click (article_clicks, at position 1)."""
    if kind == "view":
        conn.execute("INSERT INTO telemetry.digest_views (at, visitor, new_visitor, topic_id, digest_id, via) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (at, visitor, new_visitor, topic_id, digest_id, via))
    else:
        conn.execute("INSERT INTO telemetry.article_clicks (at, visitor, new_visitor, topic_id, digest_id, article_id, "
                     "position, via) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                     (at, visitor, new_visitor, topic_id, digest_id, article_id, via))


def test_views_and_clicks_count_once_per_visitor(v):
    event(v, "view", "a", "2026-11-16T08:00:00Z")
    event(v, "view", "a", "2026-11-16T09:00:00Z")      # a reload, same day
    event(v, "view", "a", "2026-11-17T08:00:00Z")      # the next day: a new view
    event(v, "view", "b", "2026-11-16T08:00:00Z", topic_id=2, digest_id=2)
    event(v, "click", "a", "2026-11-16T08:01:00Z", article_id=7)
    event(v, "click", "a", "2026-11-16T08:05:00Z", article_id=7)  # same article again
    event(v, "click", "c", "2026-11-16T10:00:00Z", article_id=8, new_visitor=1, via="email")  # a lone new reader

    assert reach.totals(v, None) == {"views": 3, "clicks": 2, "readers": 3, "automated_visitors": 0}
    per_topic = reach.per_topic(v, None)
    assert (per_topic[1]["views"], per_topic[1]["clicks"], per_topic[1]["readers"]) == (2, 2, 2)
    assert reach.per_week(v, None) == {"2026-11-16": {"week": "2026-11-16", "views": 3, "clicks": 2, "readers": 3}}
    assert reach.totals(v, "2026-11-17T00:00:00Z")["views"] == 1


def test_per_week_counts_a_reader_of_several_topics_once(v):
    event(v, "view", "a", "2026-11-16T08:00:00Z")
    event(v, "view", "a", "2026-11-16T08:00:00Z", topic_id=2, digest_id=2)
    event(v, "view", "b", "2026-11-17T08:00:00Z", topic_id=3, digest_id=3)
    assert reach.per_week(v, None, [1, 2])["2026-11-16"]["readers"] == 1
    assert reach.per_week(v, None, [1, 2])["2026-11-16"]["views"] == 2
    assert reach.per_week(v, None, [3])["2026-11-16"]["readers"] == 1
    assert reach.per_week(v, None, [])  == {}
    assert reach.per_week(v, None)["2026-11-16"]["readers"] == 2


def test_likes_per_topic_since(v):
    v.execute("INSERT INTO telemetry.likes (visitor, article_id, topic_id, digest_id, created_at, updated_at) "
              "VALUES ('a', 1, 1, 5, '2026-11-01T00:00:00Z', 'x'), ('b', 1, 1, 5, '2026-11-20T00:00:00Z', 'x')")
    assert reach.likes_per_topic(v) == {1: 2} and reach.likes_per_topic(v, "2026-11-10T00:00:00Z") == {1: 1}


def test_page_views_count_once_per_visitor_per_day(v):
    v.executemany("INSERT INTO telemetry.page_views (at, page, visitor) VALUES (?, ?, ?)", [
        ("2026-11-16T08:00:00Z", "uitleg", "a"), ("2026-11-16T09:00:00Z", "uitleg", "a"),
        ("2026-11-17T08:00:00Z", "uitleg", "a"), ("2026-11-17T08:00:00Z", "uitleg", "b"),
        ("2026-11-17T08:00:00Z", "artikelen", "b")])
    assert reach.page_views(v, None) == {"nieuwsbrieven": {"views": 0, "visitors": 0},
                                         "artikelen": {"views": 1, "visitors": 1},
                                         "uitleg": {"views": 3, "visitors": 2}}
    assert reach.page_views(v, "2026-11-17T00:00:00Z")["uitleg"] == {"views": 2, "visitors": 2}


def test_traffic_counts_visitors_of_the_whole_site(v):
    event(v, "view", "a", "2026-11-16T08:00:00Z")
    event(v, "click", "a", "2026-11-16T08:01:00Z", article_id=7)
    v.executemany("INSERT INTO telemetry.page_views (at, page, visitor) VALUES (?, ?, ?)", [
        ("2026-11-16T09:00:00Z", "uitleg", "a"), ("2026-11-17T09:00:00Z", "uitleg", "b"),  # b: only the pages
        ("2026-11-17T10:00:00Z", "artikelen", "b"), ("2026-11-23T10:00:00Z", "artikelen", "b")])
    assert reach.traffic(v, None, "week") == {
        "2026-11-16": {"visitors": 2, "page_views": 3, "views": 1, "clicks": 1},
        "2026-11-23": {"visitors": 1, "page_views": 1, "views": 0, "clicks": 0}}
    assert reach.traffic(v, None, "day") == {
        "2026-11-16": {"visitors": 1, "page_views": 1, "views": 1, "clicks": 1},
        "2026-11-17": {"visitors": 1, "page_views": 2, "views": 0, "clicks": 0},
        "2026-11-23": {"visitors": 1, "page_views": 1, "views": 0, "clicks": 0}}
    # over the period, b is one visitor however many days; a reader of editions only counts too
    assert reach.site_totals(v, None) == {"visitors": 2, "page_views": 4, "views": 1, "clicks": 1,
                                          "automated_visitors": 0}
    assert reach.site_totals(v, "2026-11-17T00:00:00Z")["visitors"] == 1


def test_automatic_visitors_are_left_out_entirely(v):
    """The pattern seen on the Pi after a send (2026-11-23), in small."""
    # The send: a scanner follows the links, a new visitor per link, within seconds; one keeps the cookie.
    for n, article in enumerate((1, 2, 3, 4)):
        event(v, "click", f"scan{n}", f"2026-11-23T06:43:3{n}Z", article_id=article, new_visitor=1, via="email")
    event(v, "click", "keeper", "2026-11-23T06:43:36Z", article_id=5, new_visitor=1, via="email")
    event(v, "click", "keeper", "2026-11-23T06:43:37Z", article_id=6, via="email")
    # Someone opens the edition in that same burst, and keeps reading all day: a person.
    event(v, "view", "me", "2026-11-23T06:43:35Z", new_visitor=1)
    v.execute("INSERT INTO telemetry.page_views (at, page, visitor) VALUES ('2026-11-23T17:23:04Z', 'uitleg', 'me')")
    # Later, a reader opens it, and three machines check the link in the same second; the reader clicks on.
    event(v, "view", "reader", "2026-11-23T11:50:51Z", new_visitor=1)
    event(v, "click", "reader", "2026-11-23T11:51:30Z", article_id=2)
    for n in range(3):
        event(v, "view", f"check{n}", "2026-11-23T11:50:49Z", new_visitor=1)
    # Two people arriving 49 seconds apart are not a burst.
    event(v, "view", "early", "2026-11-23T13:53:21Z", new_visitor=1)
    event(v, "view", "late", "2026-11-23T13:54:10Z", new_visitor=1)

    totals = reach.totals(v, None)
    assert totals["automated_visitors"] == 8  # scan0-3, keeper, check0-2
    assert (totals["readers"], totals["views"], totals["clicks"]) == (4, 4, 1)
    assert reach.page_views(v, None)["uitleg"] == {"views": 1, "visitors": 1}
    assert reach.traffic(v, None)["2026-11-23"]["visitors"] == 4
    assert reach.site_totals(v, None)["automated_visitors"] == 8


def test_a_one_off_page_visitor_without_a_cookie_is_left_out(v):
    """Port scanners on the public address: each hit a cookieless new visitor of a page, never seen again."""
    v.executemany("INSERT INTO telemetry.page_views (at, page, visitor, new_visitor) VALUES (?, ?, ?, ?)", [
        ("2026-11-16T03:12:00Z", "nieuwsbrieven", "scanner1", 1),
        ("2026-11-16T09:47:00Z", "nieuwsbrieven", "scanner2", 1),
        ("2026-11-16T08:00:00Z", "nieuwsbrieven", "person", 1),    # comes back: both views count
        ("2026-11-18T08:00:00Z", "uitleg", "person", 0),
        ("2026-11-16T10:00:00Z", "artikelen", "browser", 1),       # opens an edition next: counts
        ("2026-11-16T12:00:00Z", "uitleg", "old", 0)])             # had the cookie already: counts
    event(v, "view", "browser", "2026-11-16T10:01:00Z")
    event(v, "click", "mailer", "2026-11-16T11:00:00Z", article_id=3, new_visitor=1, via="email")  # one click: a reader
    assert reach.page_views(v, None) == {"nieuwsbrieven": {"views": 1, "visitors": 1},
                                         "artikelen": {"views": 1, "visitors": 1},
                                         "uitleg": {"views": 2, "visitors": 2}}
    totals = reach.site_totals(v, None)
    assert (totals["visitors"], totals["automated_visitors"]) == (4, 2)  # person, browser, old, mailer
    assert reach.totals(v, None)["readers"] == 2  # browser and mailer


def test_a_burst_is_new_visitors_at_most_burst_seconds_apart(v):
    """Whole seconds: three arrivals exactly BURST_SECONDS apart are a burst, one more second apart are not."""
    for n, at in enumerate(("08:00:00", "08:00:10", "08:00:10")):
        event(v, "view", f"a{n}", f"2026-11-23T{at}Z", new_visitor=1)
    for n, at in enumerate(("09:00:00", "09:00:11", "09:00:11")):  # b0 is alone; b1 and b2 only two
        event(v, "view", f"b{n}", f"2026-11-23T{at}Z", new_visitor=1)
    assert reach.totals(v, None)["automated_visitors"] == 3


def test_likes_per_edition(v):
    v.execute("INSERT INTO telemetry.likes (visitor, article_id, topic_id, digest_id, created_at, updated_at) "
              "VALUES ('a', 1, 1, 5, 'x', 'x'), ('b', 1, 1, 5, 'x', 'x')")
    assert reach.likes_per_edition(v, 1) == {5: 2} and reach.likes_per_edition(v, 1)[9] == 0


def file_call(conn, called_at, topic_id=1, tokens=1_000_000):
    conn.execute("INSERT INTO llm_calls (called_at, stage, topic_id, model, input_tokens, output_tokens) "
                 "VALUES (?, 'triage', ?, 'haiku', ?, 0)", (called_at, topic_id, tokens))
    conn.commit()


def test_cost_per_week(conn):
    file_call(conn, "2026-11-16T06:00:00Z")
    file_call(conn, "2026-11-22T23:00:00Z", topic_id=2)  # Sunday: same week
    file_call(conn, "2026-11-23T00:15:00Z")              # Monday: the next
    assert costs.per_week(conn, None, PRICES) == {"2026-11-16": 2.0, "2026-11-23": 1.0}


def test_cost_per_week_per_office_role(conn):
    file_call(conn, "2026-11-16T06:00:00Z")  # triage: the intern
    conn.execute("INSERT INTO llm_calls (called_at, stage, topic_id, model, input_tokens, output_tokens) "
                 "VALUES ('2026-11-17T07:00:00Z', 'digest_write', 1, 'haiku', 3000000, 0)")
    conn.commit()
    conn.execute("INSERT INTO llm_calls (called_at, stage, division, model, input_tokens, output_tokens) "
                 "VALUES ('2026-11-17T07:05:00Z', 'chief_final', 'asds', 'haiku', 2000000, 0)")
    conn.commit()
    assert costs.per_week_by_role(conn, None, PRICES) == {"2026-11-16": {"intern": 1.0, "editor": 3.0, "chief": 2.0}}
    bill = costs.bill(conn, "", "2026-12-01T00:00:00Z", PRICES)
    assert bill.office_roles() == {"intern": 1.0, "editor": 3.0, "chief": 2.0}


def test_an_edition_costs_what_was_filed_since_the_previous_one(conn):
    first, second = add_digest(conn, status="sent"), add_digest(conn, status="sent")
    add_digest(conn)  # a draft: not an edition yet
    conn.execute("UPDATE digests SET created_at = '2026-11-09T07:00:00Z' WHERE id = ?", (first,))
    conn.execute("UPDATE digests SET created_at = '2026-11-16T07:00:00Z' WHERE id = ?", (second,))
    file_call(conn, "2026-11-01T00:00:00Z")  # more than a week before the first: in no edition
    file_call(conn, "2026-11-05T00:00:00Z")
    file_call(conn, "2026-11-09T07:00:00Z")  # the first's own write call, filed the same second
    file_call(conn, "2026-11-12T00:00:00Z")
    file_call(conn, "2026-11-12T00:00:00Z", topic_id=2)  # another topic

    editions = costs.sent_editions(conn, 1, PRICES)
    assert [(e["id"], e["cost"]) for e in editions] == [(second, 1.0), (first, 2.0)]
