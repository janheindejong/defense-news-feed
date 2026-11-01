"""Resolve Google News RSS links to the publisher's URL.

Google News links (news.google.com/rss/articles/<id>) don't redirect with a
plain HTTP redirect, and from the EU they land on a cookie-consent page. This
does what the Google News web page does: read a signature and timestamp from
the article page, then ask Google's batchexecute endpoint for the real URL.

This relies on undocumented Google internals and may break when Google changes
its site. Failures raise GoogleNewsError; the article is then marked as failed.
"""

import json
import re
from urllib.parse import urlsplit

import httpx

# Pretend consent was given, so Google doesn't redirect to consent.google.com.
CONSENT_COOKIES = {"SOCS": "CAI", "CONSENT": "YES+"}
BATCH_URL = "https://news.google.com/_/DotsSplashUi/data/batchexecute"

SIGNATURE = re.compile(r'data-n-a-sg="([^"]+)"')
TIMESTAMP = re.compile(r'data-n-a-ts="([^"]+)"')


class GoogleNewsError(RuntimeError):
    pass


def is_google_news(url: str) -> bool:
    parts = urlsplit(url)
    return parts.netloc == "news.google.com" and "/articles/" in parts.path


def make_client(**kwargs) -> httpx.Client:
    """A client for Google only, so the consent cookies aren't sent to other sites."""
    return httpx.Client(cookies=CONSENT_COOKIES, follow_redirects=True, **kwargs)


def resolve(client: httpx.Client, url: str) -> str:
    """Resolve a Google News link. `client` must come from make_client()."""
    article_id = urlsplit(url).path.rsplit("/", 1)[-1]

    page = client.get(f"https://news.google.com/articles/{article_id}")
    page.raise_for_status()
    signature, timestamp = SIGNATURE.search(page.text), TIMESTAMP.search(page.text)
    if not (signature and timestamp):
        raise GoogleNewsError(f"no decoding parameters on Google News page ({page.url.host})")

    inner = [
        "garturlreq",
        [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
         "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
        article_id, int(timestamp.group(1)), signature.group(1),
    ]
    response = client.post(
        BATCH_URL,
        data={"f.req": json.dumps([[["Fbv4je", json.dumps(inner), None, "generic"]]])},
    )
    response.raise_for_status()

    try:
        payload = json.loads(response.text.split("\n\n")[1])
        resolved = json.loads(payload[0][2])[1]
    except (IndexError, TypeError, ValueError) as e:
        raise GoogleNewsError(f"unexpected batchexecute response: {e}") from e

    if not isinstance(resolved, str) or not resolved.startswith("http"):
        raise GoogleNewsError(f"unexpected resolved URL: {resolved!r}")
    return resolved
