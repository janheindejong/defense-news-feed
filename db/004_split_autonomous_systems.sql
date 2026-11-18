-- 004_split_autonomous_systems.sql — split the Autonomous Systems feed into
-- Marine, Landmacht and Lucht & Ruimte (version 3 → 4). Data only, no schema
-- change.
--
-- Apply to an existing database with:
--   sqlite3 data/news.db < db/004_split_autonomous_systems.sql
--
-- The topics are also defined in config/topics.md, which stays the source of
-- truth (the pipeline syncs names and subjects by slug). They are created here
-- so that the current subscribers of Autonomous Systems can be subscribed to
-- the three new feeds in the same step.

BEGIN;

INSERT INTO topics (slug, name, subject) VALUES
    ('marine', 'Marine', 'Nieuwsfeed Marine'),
    ('landmacht', 'Landmacht', 'Nieuwsfeed Landmacht'),
    ('lucht-en-ruimte', 'Lucht & Ruimte', 'Nieuwsfeed Lucht & Ruimte')
ON CONFLICT (slug) DO NOTHING;

UPDATE topics SET active = 0 WHERE slug = 'autonomous-systems';

-- Everyone subscribed to Autonomous Systems gets all three new feeds.
INSERT OR IGNORE INTO subscriptions (recipient_id, topic_id)
SELECT s.recipient_id, new.id
FROM subscriptions s
JOIN topics old ON old.id = s.topic_id AND old.slug = 'autonomous-systems'
JOIN topics new ON new.slug IN ('marine', 'landmacht', 'lucht-en-ruimte');

PRAGMA user_version = 4;

COMMIT;
