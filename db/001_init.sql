-- 001_init.sql — initial schema (version 1).
--
-- Apply to a new database with:
--   sqlite3 data/news.db < db/001_init.sql
--
-- Conventions:
--   * Timestamps are ISO-8601 UTC text, e.g. 2026-11-01T06:00:00Z.
--   * JSON is stored as text and validated with json_valid().
--   * foreign_keys and busy_timeout are per-connection and set by app/db.py.

-- WAL is persistent (stored in the file) and must be set outside a transaction.
PRAGMA journal_mode = WAL;

BEGIN;

-- Feeds. Synced from config/feeds.md by the fetch stage; never deleted,
-- only deactivated, because articles keep referring to them.
CREATE TABLE sources (
    id              INTEGER PRIMARY KEY,
    name            TEXT    NOT NULL,
    url             TEXT    NOT NULL UNIQUE,
    type            TEXT    NOT NULL DEFAULT 'rss' CHECK (type IN ('rss', 'scrape')),
    notes           TEXT,
    active          INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    last_fetched_at TEXT,
    last_error      TEXT,
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- One row per unique article (deduplicated on the normalized URL).
--   new       fetched, not yet scored
--   selected  scored above the threshold, waiting for extraction
--   rejected  scored below the threshold
--   extracted full text downloaded
--   failed    selected, but no full text could be downloaded (see extract_error)
CREATE TABLE articles (
    id               INTEGER PRIMARY KEY,
    source_id        INTEGER NOT NULL REFERENCES sources (id),
    url              TEXT    NOT NULL,
    url_hash         TEXT    NOT NULL UNIQUE,
    title            TEXT    NOT NULL,
    published_at     TEXT,
    rss_summary      TEXT,
    full_text        TEXT,
    extract_error    TEXT,
    status           TEXT    NOT NULL DEFAULT 'new'
                     CHECK (status IN ('new', 'selected', 'rejected', 'extracted', 'failed')),
    relevance_score  INTEGER CHECK (relevance_score BETWEEN 0 AND 10),
    relevance_reason TEXT,
    tags             TEXT    CHECK (tags IS NULL OR json_valid(tags)),
    summary          TEXT,
    fetched_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE INDEX idx_articles_status       ON articles (status);
CREATE INDEX idx_articles_published_at ON articles (published_at);
CREATE INDEX idx_articles_source_id    ON articles (source_id);

-- Weekly digests. 'draft' = generated but not (fully) sent yet.
CREATE TABLE digests (
    id           INTEGER PRIMARY KEY,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    period_start TEXT NOT NULL,
    period_end   TEXT NOT NULL,
    subject      TEXT NOT NULL,
    body_md      TEXT NOT NULL,
    body_html    TEXT NOT NULL,
    model_used   TEXT,
    status       TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'sent'))
) STRICT;

-- Which articles went into which digest, in display order.
CREATE TABLE digest_articles (
    digest_id  INTEGER NOT NULL REFERENCES digests (id) ON DELETE CASCADE,
    article_id INTEGER NOT NULL REFERENCES articles (id),
    position   INTEGER NOT NULL,
    PRIMARY KEY (digest_id, article_id)
) STRICT;

CREATE INDEX idx_digest_articles_article_id ON digest_articles (article_id);

CREATE TABLE recipients (
    id         INTEGER PRIMARY KEY,
    email      TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name       TEXT,
    active     INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- One row per digest per recipient; the UNIQUE constraint prevents double sends.
CREATE TABLE sends (
    id           INTEGER PRIMARY KEY,
    digest_id    INTEGER NOT NULL REFERENCES digests (id),
    recipient_id INTEGER NOT NULL REFERENCES recipients (id),
    sent_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    status       TEXT    NOT NULL CHECK (status IN ('sent', 'failed')),
    error        TEXT,
    UNIQUE (digest_id, recipient_id)
) STRICT;

-- Pipeline run log, shown as "pipeline health" in the front-end.
CREATE TABLE runs (
    id          INTEGER PRIMARY KEY,
    job         TEXT NOT NULL,
    started_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed')),
    stats       TEXT CHECK (stats IS NULL OR json_valid(stats)),
    error       TEXT
) STRICT;

CREATE INDEX idx_runs_started_at ON runs (started_at);

PRAGMA user_version = 1;

COMMIT;
