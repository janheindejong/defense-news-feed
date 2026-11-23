"""SQLite connection helper.

The schema lives in db/*.sql and is applied by hand with the sqlite3 tool.
This module never creates or changes tables; it refuses to run against a
database whose schema version doesn't match SCHEMA_VERSION.

What readers do (likes, views and clicks) is in a second database,
telemetry.db next to news.db, with its own schema files in db/telemetry/
(TELEMETRY_SCHEMA_VERSION): the reader site writes only there and keeps
news.db read-only.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "news.db"

# Bump together with a new db/NNN_*.sql file that sets PRAGMA user_version.
SCHEMA_VERSION = 11
# Bump together with a new db/telemetry/NNN_*.sql file.
TELEMETRY_SCHEMA_VERSION = 5


class SchemaError(RuntimeError):
    pass


def telemetry_path(news_path: Path = DB_PATH) -> Path:
    """telemetry.db lives next to news.db (so a copy of data/ brings both)."""
    return news_path.with_name("telemetry.db")


def connect(path: Path = DB_PATH, readonly: bool = False, schema_version: int = SCHEMA_VERSION) -> sqlite3.Connection:
    """Open the database. readonly=True (the reader site) refuses every write.

    For telemetry.db, pass schema_version=TELEMETRY_SCHEMA_VERSION (see connect_telemetry).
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


def connect_telemetry(news_path: Path = DB_PATH, readonly: bool = False) -> sqlite3.Connection:
    return connect(telemetry_path(news_path), readonly=readonly, schema_version=TELEMETRY_SCHEMA_VERSION)


def telemetry_available(news_path: Path = DB_PATH) -> bool:
    """telemetry.db exists once db/migrate.sh created it."""
    return telemetry_path(news_path).exists()


def attach_telemetry(conn: sqlite3.Connection, news_path: Path = DB_PATH) -> None:
    """Make telemetry.db readable as schema "telemetry" on a news.db connection (read-only), for joins.

    Detach it with conn.execute("DETACH DATABASE telemetry") when done.
    """
    path = telemetry_path(news_path)
    conn.execute("ATTACH DATABASE ? AS telemetry", (f"file:{path}?mode=ro",))
    version = conn.execute("PRAGMA telemetry.user_version").fetchone()[0]
    if version != TELEMETRY_SCHEMA_VERSION:
        conn.execute("DETACH DATABASE telemetry")
        raise SchemaError(f"telemetry.db is at schema version {version}, code expects "
                          f"{TELEMETRY_SCHEMA_VERSION}. Apply the missing files with db/migrate.sh.")


def utc_now() -> str:
    return to_iso(datetime.now(timezone.utc))


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
