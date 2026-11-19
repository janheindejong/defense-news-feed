# Topics

Each topic is a separate weekly digest with its own readers, prompts and
subscribers. All topics share the feeds in `feeds.md`: every topic scores every
article. The pipeline reads every table row below (`| Slug | Name | Subject | Active |`).

- **Slug**: the directory under `config/topics/` that holds the topic's files.
  Never change it once digests exist; it is how the database knows the topic.
- **Name**: shown in the front-ends and in the email header.
- **Subject**: start of the email subject, followed by the week number and the
  headline, e.g. "Autonomous Systems Digest, week 47: …".
- **Active**: `yes` or `no`. An inactive topic is not scored, written or sent;
  its history is kept.

Each topic directory contains:

- `context.md`: the topic's focus. The prompts get the shared
  `config/context.md` (TNO, markets, capabilities) followed by this file
  (`{{context}}`).
- `triage.md` (optional): the topic's own scoring prompt, including its tag
  list. Without it, the shared `config/prompts/triage.md` is used.
- `digest.md` (optional): the topic's own digest prompt. Without it, the shared
  `config/prompts/digest.md` is used.
- `feeds.md` (optional): extra feeds, same table format as `config/feeds.md`.
  They are added to the shared pool, so other topics score them too.

Autonomous Systems was the first, all-domain digest (until November 2026). It
is kept inactive so its editions stay in the archive; its prompts became the
shared files. The slug `lucht-en-ruimte` stays although the topic is now called
Luchtmacht: changing a slug creates a new topic.

| Slug | Name | Subject | Active |
|------|------|---------|--------|
| autonomous-systems | Autonomous Systems | Autonomous Systems Digest | no |
| marine | Autonomous Systems - Marine | Autonomous Systems - Marine | yes |
| landmacht | Autonomous Systems - Landmacht | Autonomous Systems - Landmacht | yes |
| lucht-en-ruimte | Autonomous Systems - Luchtmacht | Autonomous Systems - Luchtmacht | yes |
