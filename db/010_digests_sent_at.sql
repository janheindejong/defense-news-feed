-- 010_digests_sent_at.sql — one rule for "sent" (version 10).
--
-- digests.sent_at is when the edition first reached a recipient; NULL while
-- nobody has it. An edition is sent (an edition readers have) when sent_at IS
-- NOT NULL: the reader site, likes, clicks, costs and the digest's "already
-- covered" list all test that. digests.status stays the mailer's own
-- bookkeeping: 'sent' once every subscriber has it, so a partly sent edition is
-- a 'draft' with a sent_at.
--
-- A trigger on sends keeps sent_at in step, whoever writes the send.

BEGIN;

ALTER TABLE digests ADD COLUMN sent_at TEXT;

-- The first successful send; for an edition marked sent without sends rows, its creation.
UPDATE digests SET sent_at = COALESCE(
    (SELECT min(s.sent_at) FROM sends s WHERE s.digest_id = digests.id AND s.status = 'sent'),
    CASE WHEN status = 'sent' THEN created_at END);

CREATE TRIGGER sends_set_digest_sent_at AFTER INSERT ON sends
WHEN NEW.status = 'sent'
BEGIN
    UPDATE digests SET sent_at = NEW.sent_at WHERE id = NEW.digest_id AND sent_at IS NULL;
END;

CREATE TRIGGER sends_update_digest_sent_at AFTER UPDATE OF status ON sends
WHEN NEW.status = 'sent'
BEGIN
    UPDATE digests SET sent_at = NEW.sent_at WHERE id = NEW.digest_id AND sent_at IS NULL;
END;

PRAGMA user_version = 10;

COMMIT;
