-- telemetry/004_page_views.sql — views of the reader's own pages (version 3 → 4).
--
-- The reader files a row when someone opens one of its pages that isn't an
-- edition: the list of nieuwsbrieven, the articles and the explanation. Kept
-- apart from events, whose rows always belong to an edition of a topic. Same
-- rules as events: anonymous (the lezer cookie), no bots, no HEAD requests, no
-- browsers that opted out (/niet-meetellen), and on /artikelen only the page
-- itself, not the htmx requests of its filters.
--
--   page         nieuwsbrieven (/nieuwsfeeds) | artikelen | uitleg
--   visitor      the lezer cookie's id, as in events; new_visitor = 1 when the
--                browser had none yet and got it now

BEGIN;

CREATE TABLE page_views (
    id          INTEGER PRIMARY KEY,
    at          TEXT    NOT NULL,
    page        TEXT    NOT NULL CHECK (page IN ('nieuwsbrieven', 'artikelen', 'uitleg')),
    visitor     TEXT    NOT NULL,
    new_visitor INTEGER NOT NULL DEFAULT 0 CHECK (new_visitor IN (0, 1))
) STRICT;

CREATE INDEX idx_page_views_at ON page_views (at);

PRAGMA user_version = 4;

COMMIT;
