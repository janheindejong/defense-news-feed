-- 008_rescore.sql — the intern's second look (version 7 → 8).
--
-- The rescore stage judges every summarized article again for every topic,
-- now from its summary instead of the RSS snippet. It overwrites score,
-- reason, tags and status, so everything that reads article_topics uses the
-- better verdict. The first look (triage, from title and snippet) is kept in
-- the triage_* columns, so the two can be compared when tuning:
--   triage_score, triage_reason, triage_tags  the first look, copied when the
--                                             article is rescored; NULL until then
--   rescored_at                               when it was rescored; NULL = only
--                                             the first look so far

BEGIN;

ALTER TABLE article_topics ADD COLUMN triage_score INTEGER CHECK (triage_score IS NULL OR triage_score BETWEEN 0 AND 10);
ALTER TABLE article_topics ADD COLUMN triage_reason TEXT;
ALTER TABLE article_topics ADD COLUMN triage_tags TEXT CHECK (triage_tags IS NULL OR json_valid(triage_tags));
ALTER TABLE article_topics ADD COLUMN rescored_at TEXT;

PRAGMA user_version = 8;

COMMIT;
