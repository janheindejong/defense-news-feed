import pytest

from app import gnews
from app.feeds import load_feeds
from app.fetch import clean_text, normalize_url, url_hash


def test_normalize_url_removes_tracking_fragment_and_trailing_slash():
    url = "https://Example.COM/news/item/?utm_source=rss&id=5&fbclid=abc#comments"
    assert normalize_url(url) == "https://example.com/news/item?id=5"


def test_url_hash_matches_for_equivalent_urls():
    assert url_hash("https://example.com/a/") == url_hash("https://EXAMPLE.com/a?utm_medium=feed")
    assert url_hash("https://example.com/a") != url_hash("https://example.com/b")


def test_clean_text_strips_html_and_whitespace():
    assert clean_text("<p>Drone&nbsp;<b>test</b>\n\n trial</p>") == "Drone test trial"


def test_is_google_news():
    assert gnews.is_google_news("https://news.google.com/rss/articles/CBMiabc?oc=5")
    assert not gnews.is_google_news("https://news.google.com/rss/search?q=drones")
    assert not gnews.is_google_news("https://www.defensie.nl/nieuws/x")


FEEDS_MD = """# Feeds

Text outside tables is ignored.

## Group one

| Name | URL | Notes |
|------|-----|-------|
| Feed A | https://a.example/feed | first |

## Group two

| Name | URL | Notes |
|:-----|:---:|-------|
| Feed B | https://b.example/rss | |
"""


def test_load_feeds_reads_all_tables(tmp_path):
    path = tmp_path / "feeds.md"
    path.write_text(FEEDS_MD)
    feeds = load_feeds(path)
    assert [(f.name, f.url, f.notes) for f in feeds] == [
        ("Feed A", "https://a.example/feed", "first"),
        ("Feed B", "https://b.example/rss", ""),
    ]


@pytest.mark.parametrize(
    "row, message",
    [
        ("| Feed A | https://a.example/feed |", "expected 3 columns"),
        ("| Feed A | not-a-url | x |", "http"),
        ("| Feed A | https://a.example/feed | x |\n| Copy | https://a.example/feed | y |", "duplicate"),
    ],
)
def test_load_feeds_rejects_bad_rows(tmp_path, row, message):
    path = tmp_path / "feeds.md"
    path.write_text(f"| Name | URL | Notes |\n|---|---|---|\n{row}\n")
    with pytest.raises(ValueError, match=message):
        load_feeds(path)


def test_real_feeds_file_parses():
    feeds = load_feeds()
    assert len(feeds) > 10
    assert all(f.url.startswith("https://") for f in feeds)
