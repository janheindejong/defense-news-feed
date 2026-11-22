-- 011_drop_unused_source_columns.sql — remove two columns nothing reads (version 11).
--
-- sources.type ('rss' / 'scrape') was meant for scraped sites; every source is
-- an RSS feed. sources.notes copied the Notes column of the feed files, which
-- stays in config/ for humans and isn't shown anywhere.

BEGIN;

ALTER TABLE sources DROP COLUMN type;
ALTER TABLE sources DROP COLUMN notes;

PRAGMA user_version = 11;

COMMIT;
