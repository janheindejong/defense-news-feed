"""SQLite connection helper.

The schema lives in db/*.sql and is applied by hand with the sqlite3 tool.
This module never creates or changes tables; it refuses to run against a
database whose schema version doesn't match SCHEMA_VERSION.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "news.db"

# Bump together with a new db/NNN_*.sql file that sets PRAGMA user_version.
SCHEMA_VERSION = 6


class SchemaError(RuntimeError):
    pass


def connect(path: Path = DB_PATH, readonly: bool = False) -> sqlite3.Connection:
    """Open the database. readonly=True (the reader site) refuses every write."""
    if not path.exists():
        raise SchemaError(
            f"Database {path} not found. Create it with:\n"
            f"  sqlite3 {path} < db/001_init.sql"
        )

    # mode=rw: never create an empty database by accident.
    # check_same_thread=False: the web apps open a connection per request, which
    # FastAPI may run on another thread than the one that opened it.
    mode = "ro" if readonly else "rw"
    conn = sqlite3.connect(f"file:{path}?mode={mode}", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")

    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        conn.close()
        raise SchemaError(
            f"Database is at schema version {version}, code expects {SCHEMA_VERSION}. "
            f"Apply the missing db/*.sql files."
        )
    return conn


def utc_now() -> str:
    return to_iso(datetime.now(timezone.utc))


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
