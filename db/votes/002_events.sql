-- votes/002_events.sql — what readers look at and click (version 1 → 2).
--
-- The reader site files a row when someone opens an edition (view) or clicks
-- one of its articles (click, through /lees/<edition>/<article>, which then
-- redirects to the publisher). Both from the site and from the email. Used to
-- show reach and cost per view and click in the admin. Anonymous, like votes:
-- the visitor is the random id in the "lezer" cookie, never a name or address.
-- Bots (by user agent), HEAD requests, browsers that opted out
-- (/niet-meetellen) and clicks in unsent (test) editions are not filed.
--
--   kind         view | click
--   visitor      the lezer cookie's id; new_visitor = 1 when the browser had
--                none yet and got it now. A burst of clicks by new visitors
--                right after a send is typically a mail scanner (Microsoft
--                Safe Links) following every link, not readers.
--   topic_id, digest_id, article_id   news.db ids (no foreign keys across files)
--   position     clicks: digest_articles.position of the article in the edition
--   via          site | email: where the view or click came from

BEGIN;

CREATE TABLE events (
    id          INTEGER PRIMARY KEY,
    at          TEXT    NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('view', 'click')),
    visitor     TEXT    NOT NULL,
    new_visitor INTEGER NOT NULL DEFAULT 0 CHECK (new_visitor IN (0, 1)),
    topic_id    INTEGER NOT NULL,
    digest_id   INTEGER NOT NULL,
    article_id  INTEGER,
    position    INTEGER,
    via         TEXT    NOT NULL CHECK (via IN ('site', 'email')),
    CHECK ((kind = 'click') = (article_id IS NOT NULL))
) STRICT;

CREATE INDEX idx_events_at ON events (at);
CREATE INDEX idx_events_digest ON events (digest_id, kind);
CREATE INDEX idx_events_article ON events (article_id);

PRAGMA user_version = 2;

COMMIT;
