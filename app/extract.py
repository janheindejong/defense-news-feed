"""Stage 3: download the full text of selected articles.

Google News links are first resolved to the publisher's URL. The article text is
extracted from the HTML with trafilatura.

- Success: status 'extracted', full_text and final_url set.
- Permanent failure (404, paywall, consent page, no article text): status
  'failed' with extract_error. The digest can still list it as a headline.
- Temporary failure (timeout, 429, 5xx): stays 'selected' and is retried on the
  next run, until GIVE_UP_AFTER_DAYS after it was fetched.
"""

import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
import trafilatura

from app import gnews
from app.db import to_iso, utc_now

log = logging.getLogger(__name__)

# Article pages are meant for browsers and many sites block other user agents.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)
TIMEOUT = 30.0
# Minimum seconds between two requests to the same host.
HOST_DELAY = 2.0
# Shorter "articles" are usually a paywall teaser, cookie wall or error page.
MIN_TEXT_CHARS = 500
GIVE_UP_AFTER_DAYS = 2


class ExtractError(RuntimeError):
    def __init__(self, message: str, final_url: str | None = None):
        super().__init__(message)
        # Publisher URL if it was resolved before the failure, so readers still get a direct link.
        self.final_url = final_url


class PermanentError(ExtractError):
    pass


class TemporaryError(ExtractError):
    pass


def run(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT id, url, title, fetched_at FROM articles WHERE status = 'selected' ORDER BY id"
    ).fetchall()
    stats = {"articles": len(rows), "extracted": 0, "failed": 0, "retry_later": 0}
    give_up_before = to_iso(datetime.now(timezone.utc) - timedelta(days=GIVE_UP_AFTER_DAYS))
    throttle = HostThrottle(HOST_DELAY)

    headers = {"User-Agent": BROWSER_USER_AGENT, "Accept-Language": "en,nl;q=0.8"}
    with (
        httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client,
        gnews.make_client(headers=headers, timeout=TIMEOUT) as google,
    ):
        for row in rows:
            try:
                final_url, text = extract_article(client, google, throttle, row["url"])
            except PermanentError as e:
                mark_failed(conn, row["id"], str(e), e.final_url)
                stats["failed"] += 1
                log.info("#%d failed: %s", row["id"], e)
                continue
            except TemporaryError as e:
                if row["fetched_at"] < give_up_before:
                    mark_failed(conn, row["id"], f"gave up after retries: {e}", e.final_url)
                    stats["failed"] += 1
                else:
                    stats["retry_later"] += 1
                log.info("#%d temporary failure: %s", row["id"], e)
                continue

            with conn:
                conn.execute(
                    """
                    UPDATE articles
                    SET status = 'extracted', full_text = ?, final_url = ?, extracted_at = ?, extract_error = NULL
                    WHERE id = ?
                    """,
                    (text, final_url, utc_now(), row["id"]),
                )
            stats["extracted"] += 1
            log.info("#%d extracted %d chars from %s", row["id"], len(text), urlsplit(final_url).netloc)

    return stats


def extract_article(client: httpx.Client, google: httpx.Client, throttle: "HostThrottle", url: str) -> tuple[str, str]:
    """Return (final URL, article text), or raise PermanentError / TemporaryError."""
    resolved = None
    try:
        if gnews.is_google_news(url):
            throttle.wait("news.google.com")
            url = resolved = gnews.resolve(google, url)

        throttle.wait(urlsplit(url).netloc)
        response = client.get(url)
    except gnews.GoogleNewsError as e:
        raise PermanentError(str(e)) from e
    except httpx.HTTPStatusError as e:
        raise classify_status(e.response.status_code, e.request.url, resolved) from e
    except httpx.HTTPError as e:
        raise TemporaryError(f"{type(e).__name__}: {e}", resolved) from e

    if response.status_code != 200:
        raise classify_status(response.status_code, response.url, resolved)

    final_url = str(response.url)
    text = trafilatura.extract(
        response.text,
        url=final_url,
        favor_precision=True,
        include_comments=False,
        include_tables=False,
        deduplicate=True,
    )
    if not text or len(text) < MIN_TEXT_CHARS:
        # Keep the pre-redirect URL: a consent-page redirect target is useless to readers.
        raise PermanentError(
            f"no article text at {urlsplit(final_url).netloc} "
            f"({len(text or '')} chars; paywall or consent page?)",
            resolved,
        )
    return final_url, text


def classify_status(status: int, url, resolved: str | None) -> ExtractError:
    message = f"HTTP {status} from {httpx.URL(str(url)).host}"
    if status == 429 or status >= 500:
        return TemporaryError(message, resolved)
    return PermanentError(message, resolved)


def mark_failed(conn: sqlite3.Connection, article_id: int, error: str, final_url: str | None) -> None:
    with conn:
        conn.execute(
            "UPDATE articles SET status = 'failed', extract_error = ?, final_url = ?, extracted_at = ? WHERE id = ?",
            (error, final_url, utc_now(), article_id),
        )


class HostThrottle:
    """Keep at least `delay` seconds between requests to the same host."""

    def __init__(self, delay: float):
        self.delay = delay
        self.last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        elapsed = time.monotonic() - self.last.get(host, float("-inf"))
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self.last[host] = time.monotonic()
