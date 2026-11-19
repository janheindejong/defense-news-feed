-- 005_rename_topic_slugs.sql — give the three Autonomous Systems topics slugs
-- that match their names (version 4 → 5). Data only, no schema change.
--
--   marine          → autonomous-systems-marine
--   landmacht       → autonomous-systems-landmacht
--   lucht-en-ruimte → autonomous-systems-luchtmacht
--
-- The slug is how the pipeline matches config/topics.md to the database, so
-- apply this together with the config change, before the next pipeline run
-- (the code refuses a database at schema version 4). Scores, digests and
-- subscriptions refer to the topic id and stay attached.

BEGIN;

UPDATE topics SET slug = 'autonomous-systems-marine' WHERE slug = 'marine';
UPDATE topics SET slug = 'autonomous-systems-landmacht' WHERE slug = 'landmacht';
UPDATE topics SET slug = 'autonomous-systems-luchtmacht' WHERE slug = 'lucht-en-ruimte';

PRAGMA user_version = 5;

COMMIT;
