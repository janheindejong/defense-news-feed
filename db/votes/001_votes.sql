-- votes/001_votes.sql — readers' votes on the articles in an edition, in their
-- own database data/votes.db (version 0 → 1).
--
-- Separate from news.db so the reader site can keep news.db read-only: this is
-- the only file it writes. The ids refer to news.db (articles, topics,
-- digests); SQLite can't check foreign keys across files, so there are none.
-- Join the two with ATTACH (see web/admin/app.py, votes page).
--
-- A voter is an anonymous random id from a browser cookie: one vote per
-- browser per article per topic. Voting again changes it; withdrawing a vote
-- deletes the row.

BEGIN;

CREATE TABLE votes (
    voter      TEXT    NOT NULL,                                  -- random id from the reader's cookie
    article_id INTEGER NOT NULL,                                  -- news.db articles.id
    topic_id   INTEGER NOT NULL,                                  -- news.db topics.id: the tags are per topic
    digest_id  INTEGER NOT NULL,                                  -- news.db digests.id: the edition voted in
    vote       INTEGER NOT NULL CHECK (vote IN (-1, 1)),
    via        TEXT    NOT NULL CHECK (via IN ('site', 'email')), -- a button on the site, or a link in the email
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    PRIMARY KEY (voter, article_id, topic_id)
) STRICT;

CREATE INDEX idx_votes_article_topic ON votes (article_id, topic_id);
CREATE INDEX idx_votes_digest ON votes (digest_id);

PRAGMA user_version = 1;

COMMIT;
