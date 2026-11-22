-- 009_llm_calls.sql — what each Claude call cost, in tokens (version 8 → 9).
--
-- One row per API call that returned a response, also when the answer was
-- then rejected (a digest that failed validation, a batch that hit
-- max_tokens): those tokens are billed too. Tokens are filed, not money;
-- app/costs.py prices them with config/prices.md when a page is shown, so a
-- price change doesn't rewrite history.
--
--   stage       triage (first look), summarize, rescore (second look),
--               digest_plan, digest_write (the editor's two calls)
--   topic_id    the topic the call was for; NULL for summarize, whose one
--               summary serves every topic (its cost is shared out over the
--               topics that selected the article, see app/costs.py)
--   article_id  summarize only: the article summarized
--   model       the model that answered (from the response, so a server-side
--               fallback is priced as the model that ran)
--   input_tokens        uncached input
--   cache_read_tokens   input read from the prompt cache
--   cache_write_tokens  input written to the prompt cache

BEGIN;

CREATE TABLE llm_calls (
    id                 INTEGER PRIMARY KEY,
    called_at          TEXT    NOT NULL,
    stage              TEXT    NOT NULL CHECK (stage IN
                           ('triage', 'summarize', 'rescore', 'digest_plan', 'digest_write')),
    topic_id           INTEGER REFERENCES topics (id),
    article_id         INTEGER REFERENCES articles (id),
    model              TEXT    NOT NULL,
    input_tokens       INTEGER NOT NULL,
    output_tokens      INTEGER NOT NULL,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE INDEX idx_llm_calls_called_at ON llm_calls (called_at);
CREATE INDEX idx_llm_calls_topic ON llm_calls (topic_id, called_at);

PRAGMA user_version = 9;

COMMIT;
