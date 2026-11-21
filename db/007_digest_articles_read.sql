-- 007_digest_articles_read.sql — how many articles the digest model read in
-- full for each edition (version 6 → 7).
--
-- The digest stage fills it when it writes an edition: the candidates with a
-- downloaded full text. The reader site shows it as "gelezen artikelen". It
-- stays NULL for editions written before this column existed; the reader
-- then estimates the number from the articles selected in that period.

BEGIN;

ALTER TABLE digests ADD COLUMN articles_read INTEGER;

PRAGMA user_version = 7;

COMMIT;
