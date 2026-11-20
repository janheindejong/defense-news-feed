-- 006_divisions.sql — the DSS divisions, and the division of each topic
-- (version 5 → 6).
--
-- Both are synced from config (config/divisions.md and the Division column of
-- config/topics.md) by the pipeline, like the topics themselves. The front-ends
-- use them to group the topics per division. Divisions are never deleted,
-- because topics keep referring to them.
--
-- All existing topics belong to Autonomous Systems & Decision Support; that
-- row is added here so the front-ends group them before the next pipeline run.

BEGIN;

--   position  order of the row in config/divisions.md (headings in that order)
CREATE TABLE divisions (
    slug     TEXT    PRIMARY KEY,
    name     TEXT    NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
) STRICT;

INSERT INTO divisions (slug, name, position)
VALUES ('asds', 'Autonomous Systems & Decision Support', 4);

-- NULL: a topic for all of DSS.
ALTER TABLE topics ADD COLUMN division TEXT REFERENCES divisions (slug);

UPDATE topics SET division = 'asds';

PRAGMA user_version = 6;

COMMIT;
