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

- `context.md`: who the readers are and what is relevant to them (`{{context}}`
  in the prompts).
- `triage.md`: the scoring prompt, including the topic's tag list.
- `digest.md`: the digest prompt (language, length, structure).
- `feeds.md` (optional): extra feeds, same table format as `config/feeds.md`.
  They are added to the shared pool, so other topics score them too.

| Slug | Name | Subject | Active |
|------|------|---------|--------|
| autonomous-systems | Autonomous Systems | Autonomous Systems Digest | yes |
