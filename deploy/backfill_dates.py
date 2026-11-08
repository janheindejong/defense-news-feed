#!/usr/bin/env python3
"""One-off: correct published_at of already extracted articles from the page's own date.

Newly extracted articles get this in the extract stage. Sends no email and
calls no AI. Prints the changes; only writes with --apply.

    .venv/bin/python deploy/backfill_dates.py [--apply]
"""

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, extract  # noqa: E402

DAYS_BACK = 14


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the corrections to the database")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    conn = db.connect()
    cutoff = db.to_iso(datetime.now(timezone.utc) - timedelta(days=DAYS_BACK))
    rows = conn.execute(
        "SELECT id, title, final_url, published_at FROM articles "
        "WHERE status = 'extracted' AND final_url IS NOT NULL AND published_at >= ? ORDER BY id",
        (cutoff,),
    ).fetchall()

    throttle = extract.HostThrottle(extract.HOST_DELAY)
    headers = {"User-Agent": extract.BROWSER_USER_AGENT, "Accept-Language": "en,nl;q=0.8"}
    changed = no_date = unreachable = 0
    with httpx.Client(headers=headers, timeout=extract.TIMEOUT, follow_redirects=True) as client:
        for row in rows:
            throttle.wait(urlsplit(row["final_url"]).netloc)
            try:
                response = client.get(row["final_url"])
            except httpx.HTTPError:
                unreachable += 1
                continue
            if response.status_code != 200:
                unreachable += 1
                continue
            page = extract.page_date(response.text, str(response.url))
            no_date += page is None
            published = extract.corrected_date(row["published_at"], page)
            if published == row["published_at"]:
                continue
            changed += 1
            print(f"#{row['id']} {row['published_at'][:10]} -> {published[:10]}  {row['final_url'][:90]}")
            if args.apply:
                with conn:
                    conn.execute("UPDATE articles SET published_at = ? WHERE id = ?", (published, row["id"]))

    print(f"\n{len(rows)} articles checked, {changed} dates {'corrected' if args.apply else 'would change'}, "
          f"{no_date} without a page date, {unreachable} unreachable")


if __name__ == "__main__":
    main()
