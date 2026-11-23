-- telemetry/005_split_events.sql — events split into digest_views and article_clicks (version 4 → 5).
--
-- events held two kinds of row, a view of an edition and a click on one of its
-- articles, with article_id and position empty for views. Each kind now has a
-- table of its own, next to page_views and likes, with only its own columns.
-- The rows are copied with their ids, so nothing about them changes; then
-- events is dropped (db/migrate.sh backs the database up first). The rules for
-- what is filed are those of 002_events.sql.
--
-- digest_views    someone opened an edition (/nieuwsfeeds/<slug>[/<edition>])
-- article_clicks  someone followed an article link of an edition, on the site
--                 or in the email (/lees/<edition>/<article>)
--
--   visitor      the lezer cookie's id; new_visitor = 1 when the browser had
--                none yet and got it now (a burst of new-visitor clicks right
--                after a send is a mail scanner, see app/reach.py)
--   topic_id, digest_id, article_id   news.db ids (no foreign keys across files)
--   position     the article's digest_articles.position in the edition
--   via          site | email: where the view or click came from

BEGIN;

CREATE TABLE digest_views (
    id          INTEGER PRIMARY KEY,
    at          TEXT    NOT NULL,
    visitor     TEXT    NOT NULL,
    new_visitor INTEGER NOT NULL DEFAULT 0 CHECK (new_visitor IN (0, 1)),
    topic_id    INTEGER NOT NULL,
    digest_id   INTEGER NOT NULL,
    via         TEXT    NOT NULL CHECK (via IN ('site', 'email'))
) STRICT;

CREATE TABLE article_clicks (
    id          INTEGER PRIMARY KEY,
    at          TEXT    NOT NULL,
    visitor     TEXT    NOT NULL,
    new_visitor INTEGER NOT NULL DEFAULT 0 CHECK (new_visitor IN (0, 1)),
    topic_id    INTEGER NOT NULL,
    digest_id   INTEGER NOT NULL,
    article_id  INTEGER NOT NULL,
    position    INTEGER NOT NULL,
    via         TEXT    NOT NULL CHECK (via IN ('site', 'email'))
) STRICT;

INSERT INTO digest_views (id, at, visitor, new_visitor, topic_id, digest_id, via)
SELECT id, at, visitor, new_visitor, topic_id, digest_id, via FROM events WHERE kind = 'view';

-- The reader always filed a click's position; 0 would mark one that was missing.
INSERT INTO article_clicks (id, at, visitor, new_visitor, topic_id, digest_id, article_id, position, via)
SELECT id, at, visitor, new_visitor, topic_id, digest_id, article_id, COALESCE(position, 0), via
FROM events WHERE kind = 'click';

DROP TABLE events;

CREATE INDEX idx_digest_views_at ON digest_views (at);
CREATE INDEX idx_digest_views_digest ON digest_views (digest_id);
CREATE INDEX idx_article_clicks_at ON article_clicks (at);
CREATE INDEX idx_article_clicks_digest ON article_clicks (digest_id);
CREATE INDEX idx_article_clicks_article ON article_clicks (article_id);

PRAGMA user_version = 5;

COMMIT;
