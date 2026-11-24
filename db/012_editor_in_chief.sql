-- 012_editor_in_chief.sql — the editor-in-chief (version 12).
--
-- The editor-in-chief (Opus) works per division: it reviews the plans of all
-- the division's topics before they are written (stage chief_plan) and checks
-- the written editions together (stage chief_final). One call serves every
-- topic of the division, so it is filed with topic_id NULL and the division's
-- slug; app/costs.py shares its cost out over the division's active topics.
--
-- SQLite can't change a CHECK constraint, so llm_calls is rebuilt with the
-- new stages and the division column; its rows and ids are kept.
--
-- digests.chief_notes: what the editor-in-chief changed or noticed for this
-- edition, as JSON (see app/chief.py), shown in the admin. NULL when it didn't
-- review the edition.

BEGIN;

CREATE TABLE llm_calls_new (
    id                 INTEGER PRIMARY KEY,
    called_at          TEXT    NOT NULL,
    stage              TEXT    NOT NULL CHECK (stage IN
                           ('triage', 'summarize', 'rescore', 'digest_plan', 'digest_write',
                            'chief_plan', 'chief_final')),
    topic_id           INTEGER REFERENCES topics (id),
    article_id         INTEGER REFERENCES articles (id),
    division           TEXT,
    model              TEXT    NOT NULL,
    input_tokens       INTEGER NOT NULL,
    output_tokens      INTEGER NOT NULL,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0
) STRICT;

INSERT INTO llm_calls_new (id, called_at, stage, topic_id, article_id, model, input_tokens, output_tokens,
                           cache_read_tokens, cache_write_tokens)
SELECT id, called_at, stage, topic_id, article_id, model, input_tokens, output_tokens,
       cache_read_tokens, cache_write_tokens
FROM llm_calls;

DROP TABLE llm_calls;
ALTER TABLE llm_calls_new RENAME TO llm_calls;

CREATE INDEX idx_llm_calls_called_at ON llm_calls (called_at);
CREATE INDEX idx_llm_calls_topic ON llm_calls (topic_id, called_at);

ALTER TABLE digests ADD COLUMN chief_notes TEXT;

PRAGMA user_version = 12;

COMMIT;
