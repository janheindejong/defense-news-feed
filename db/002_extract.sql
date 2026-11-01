-- 002_extract.sql — columns for the extract stage (version 1 → 2).
--
-- Apply to an existing database with:
--   sqlite3 data/news.db < db/002_extract.sql

BEGIN;

-- Publisher URL after resolving redirects (Google News links point to Google).
-- This is the link to show readers; url stays the feed's original link.
ALTER TABLE articles ADD COLUMN final_url TEXT;

ALTER TABLE articles ADD COLUMN extracted_at TEXT;

PRAGMA user_version = 2;

COMMIT;
