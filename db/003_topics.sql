-- 003_topics.sql — several digests ("topics") on one shared article pool (version 2 → 3).
--
-- Apply to an existing database with:
--   sqlite3 data/news.db < db/003_topics.sql
--
-- Fetch and extract stay shared. Triage scores, digests and subscriptions are
-- per topic. The relevance columns on articles move to article_topics; the
-- existing scores, digests and recipients become topic 1 (autonomous-systems).

BEGIN;

-- Synced from config/topics.md by the pipeline, keyed by slug. Never deleted,
-- only deactivated, because digests and scores keep referring to them.
CREATE TABLE topics (
    id         INTEGER PRIMARY KEY,
    slug       TEXT    NOT NULL UNIQUE,
    name       TEXT    NOT NULL,
    subject    TEXT    NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

INSERT INTO topics (id, slug, name, subject)
VALUES (1, 'autonomous-systems', 'Autonomous Systems', 'Autonomous Systems Digest');

-- One row per article per topic that scored it.
--   status    the topic's triage verdict: selected (score >= threshold, not a
--             duplicate) or rejected
--   override  set by hand in the admin site: 'include' puts the article in the
--             topic's digest candidates whatever the score, 'exclude' keeps it out
CREATE TABLE article_topics (
    article_id   INTEGER NOT NULL REFERENCES articles (id),
    topic_id     INTEGER NOT NULL REFERENCES topics (id),
    score        INTEGER NOT NULL CHECK (score BETWEEN 0 AND 10),
    reason       TEXT,
    tags         TEXT    CHECK (tags IS NULL OR json_valid(tags)),
    status       TEXT    NOT NULL CHECK (status IN ('selected', 'rejected')),
    duplicate_of INTEGER,
    override     TEXT    CHECK (override IS NULL OR override IN ('include', 'exclude')),
    scored_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (article_id, topic_id)
) STRICT;

CREATE INDEX idx_article_topics_topic ON article_topics (topic_id, status);

-- Existing scores become topic 1. Triage wrote duplicates as
-- "Duplicate of #N. <reason>"; split that into duplicate_of and the reason.
INSERT INTO article_topics (article_id, topic_id, score, reason, tags, status, duplicate_of, scored_at)
SELECT id, 1, relevance_score,
       CASE WHEN relevance_reason LIKE 'Duplicate of #%. %'
            THEN substr(relevance_reason, instr(relevance_reason, '. ') + 2)
            ELSE relevance_reason END,
       tags,
       CASE WHEN status = 'rejected' THEN 'rejected' ELSE 'selected' END,
       CASE WHEN relevance_reason LIKE 'Duplicate of #%. %'
            THEN CAST(substr(relevance_reason, 15, instr(relevance_reason, '. ') - 15) AS INTEGER) END,
       fetched_at
FROM articles
WHERE relevance_score IS NOT NULL;

-- articles.status is now the shared lifecycle: new (not scored by every active
-- topic yet), selected (wanted by at least one topic), rejected (by none),
-- extracted, failed.
ALTER TABLE articles DROP COLUMN relevance_score;
ALTER TABLE articles DROP COLUMN relevance_reason;
ALTER TABLE articles DROP COLUMN tags;

-- Feeds from a topic's own feeds.md (NULL = the shared config/feeds.md).
-- For display only: every topic scores every article.
ALTER TABLE sources ADD COLUMN topic_id INTEGER REFERENCES topics (id);

-- Every digest belongs to a topic. Nullable only because SQLite can't add a
-- NOT NULL foreign key column; the code always sets it.
ALTER TABLE digests ADD COLUMN topic_id INTEGER REFERENCES topics (id);
UPDATE digests SET topic_id = 1;
CREATE INDEX idx_digests_topic ON digests (topic_id, created_at);

-- Which recipients get which topic's digest. Managed in the admin site.
CREATE TABLE subscriptions (
    recipient_id INTEGER NOT NULL REFERENCES recipients (id) ON DELETE CASCADE,
    topic_id     INTEGER NOT NULL REFERENCES topics (id),
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (recipient_id, topic_id)
) STRICT;

INSERT INTO subscriptions (recipient_id, topic_id) SELECT id, 1 FROM recipients;

PRAGMA user_version = 3;

COMMIT;
