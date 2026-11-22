"""Pipeline entry point.

    python run_pipeline.py daily              # fetch → triage → extract → summarize → rescore
    python run_pipeline.py weekly             # summarize → rescore → digest → email
    python run_pipeline.py --stage fetch      # a single stage

Options:
    --topic SLUG    only this topic (triage, rescore, digest, email); default: all active topics
                    in config/topics.md

Email options (weekly job or --stage email):
    --dry-run       build everything but don't send
    --to ADDRESS    send the digest to one address only (for testing)
    --no-email      skip the email stage
"""

import argparse
import functools
import json
import logging
import sys

from dotenv import load_dotenv

from app import db, digest, extract, fetch, mailer, rescore, summarize, triage

STAGE_NAMES = ["fetch", "triage", "extract", "summarize", "rescore", "digest", "email"]

JOBS = {
    "daily": ["fetch", "triage", "extract", "summarize", "rescore"],
    "weekly": ["summarize", "rescore", "digest", "email"],
}

log = logging.getLogger("pipeline")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Defense news digest pipeline")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("job", nargs="?", choices=JOBS, help="run a scheduled job")
    group.add_argument("--stage", choices=STAGE_NAMES, help="run a single stage")
    parser.add_argument("--topic", metavar="SLUG", help="only this topic (default: all active topics)")
    parser.add_argument("--dry-run", action="store_true", help="don't send email")
    parser.add_argument("--to", metavar="ADDRESS", help="send the digest to this address only")
    parser.add_argument("--no-email", action="store_true", help="skip the email stage")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    load_dotenv(db.ROOT / ".env")

    stage_functions = {
        "fetch": fetch.run,
        "triage": functools.partial(triage.run, topic=args.topic),
        "extract": extract.run,
        "summarize": summarize.run,
        "rescore": functools.partial(rescore.run, topic=args.topic),
        "digest": functools.partial(digest.run, topic=args.topic),
        "email": functools.partial(mailer.run, topic=args.topic, to=args.to, dry_run=args.dry_run),
    }

    job = args.job or f"stage:{args.stage}"
    if args.topic:
        job += f" --topic {args.topic}"
    stages = [args.stage] if args.stage else JOBS[args.job]
    if args.no_email:
        stages = [s for s in stages if s != "email"]

    try:
        conn = db.connect()
    except db.SchemaError as e:
        log.error("%s", e)
        mailer.send_alert(job, str(e))
        return 1

    with conn:
        run_id = conn.execute("INSERT INTO runs (job) VALUES (?)", (job,)).lastrowid

    stats: dict[str, dict] = {}
    try:
        for name in stages:
            log.info("stage %s: start", name)
            stats[name] = stage_functions[name](conn)
            log.info("stage %s: %s", name, stats[name])
    except Exception as e:
        log.exception("run failed")
        with conn:
            conn.execute(
                "UPDATE runs SET status = 'failed', finished_at = ?, stats = ?, error = ? WHERE id = ?",
                (db.utc_now(), json.dumps(stats), str(e), run_id),
            )
        mailer.send_alert(job, f"{type(e).__name__}: {e}")
        return 1

    with conn:
        conn.execute(
            "UPDATE runs SET status = 'ok', finished_at = ?, stats = ? WHERE id = ?",
            (db.utc_now(), json.dumps(stats), run_id),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
