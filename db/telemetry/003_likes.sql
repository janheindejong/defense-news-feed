-- telemetry/003_likes.sql — readers' likes in their own table "likes" (version 2 → 3).
--
-- This database used to be data/votes.db with a "votes" table that also held
-- thumbs down (-1) and a "via" column, from a version with a thumbs down and
-- vote links in the email. Only the like (a thumbs up on the site) is left,
-- so this keeps the likes and drops the rest (db/migrate.sh backs the
-- database up first). db/migrate.sh renames data/votes.db to
-- data/telemetry.db before applying this.
--
--   visitor     the random id in the reader's "lezer" cookie (as in events)
--   article_id, topic_id, digest_id   news.db ids: the article, the topic it
--               was liked in (its tags are per topic), the edition
-- One like per visitor per article per topic; withdrawing it deletes the row.

BEGIN;

CREATE TABLE likes (
    visitor    TEXT    NOT NULL,
    article_id INTEGER NOT NULL,
    topic_id   INTEGER NOT NULL,
    digest_id  INTEGER NOT NULL,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    PRIMARY KEY (visitor, article_id, topic_id)
) STRICT;

INSERT INTO likes (visitor, article_id, topic_id, digest_id, created_at, updated_at)
SELECT voter, article_id, topic_id, digest_id, created_at, updated_at FROM votes WHERE vote = 1;

DROP TABLE votes;

CREATE INDEX idx_likes_article_topic ON likes (article_id, topic_id);
CREATE INDEX idx_likes_digest ON likes (digest_id);

PRAGMA user_version = 3;

COMMIT;
