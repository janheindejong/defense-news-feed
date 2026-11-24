# Roadmap

Planned work, in no fixed order yet. Each item says what is there now and
what is still open. When an item is done, remove it here and describe it in
`ARCHITECTURE.md` (and `CLAUDE.md` where it changes how the project works).

## 1. Automatic email subscriptions

Readers subscribe and unsubscribe themselves, without the admin adding them
by hand.

- Now: the reader's "Abonneren" button opens a `mailto:` to `SUBSCRIBE_EMAIL`
  (`web/reader/app.py`) with the chosen topics, and the admin adds the
  subscriber in the admin site.
- Open: confirmation by email (double opt-in), limiting it to TNO addresses,
  an unsubscribe link in the email.

## 2. Editor-in-chief

A new role in the office, above the editors.

- Now: one editor (Sonnet) per topic, and the editors don't see each other's
  editions.
- Open: what the editor-in-chief does, which model, and how this fits with
  topics staying independent.

## 3. Relevance for topic

- Now: every topic scores every article (first look in triage, second look
  in rescore), stored per topic in `article_topics`.
- Open: what to add or change.

## 4. General AS&DS newsletter

A digest for the whole Autonomous Systems & Decision Support division, next to
the per-service and per-subject topics.

- Now: nine active AS&DS topics; the original all-domain
  `autonomous-systems` is inactive.
- Open: whether it is a topic of its own (with its own `context.md`) or built
  from the other topics' editions.
