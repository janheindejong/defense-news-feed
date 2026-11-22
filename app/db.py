"""SQLite connection helper.

The schema lives in db/*.sql and is applied by hand with the sqlite3 tool.
This module never creates or changes tables; it refuses to run against a
database whose schema version doesn't match SCHEMA_VERSION.

Readers' votes are in a second database, votes.db next to news.db, with its
own schema files in db/votes/ (VOTES_SCHEMA_VERSION): the reader site writes
only there and keeps news.db read-only.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "news.db"

# Bump together with a new db/NNN_*.sql file that sets PRAGMA user_version.
SCHEMA_VERSION = 9
# Bump together with a new db/votes/NNN_*.sql file.
VOTES_SCHEMA_VERSION = 2


class SchemaError(RuntimeError):
    pass


def votes_path(news_path: Path = DB_PATH) -> Path:
    """votes.db lives next to news.db (so a copy of data/ brings both)."""
    return news_path.with_name("votes.db")


def connect(path: Path = DB_PATH, readonly: bool = False, schema_version: int = SCHEMA_VERSION) -> sqlite3.Connection:
    """Open the database. readonly=True (the reader site) refuses every write.

    For votes.db, pass schema_version=VOTES_SCHEMA_VERSION (see connect_votes).
    """
    if not path.exists():
        raise SchemaError(f"Database {path} not found. Create it with: db/migrate.sh")

    # mode=rw: never create an empty database by accident.
    # check_same_thread=False: the web apps open a connection per request, which
    # FastAPI may run on another thread than the one that opened it.
    mode = "ro" if readonly else "rw"
    conn = sqlite3.connect(f"file:{path}?mode={mode}", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")

    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != schema_version:
        conn.close()
        raise SchemaError(
            f"Database {path.name} is at schema version {version}, code expects {schema_version}. "
            f"Apply the missing schema files with db/migrate.sh."
        )
    return conn


def connect_votes(news_path: Path = DB_PATH, readonly: bool = False) -> sqlite3.Connection:
    return connect(votes_path(news_path), readonly=readonly, schema_version=VOTES_SCHEMA_VERSION)


def utc_now() -> str:
    return to_iso(datetime.now(timezone.utc))


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
