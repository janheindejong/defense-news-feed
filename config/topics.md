# Topics

Each topic is a separate weekly digest with its own readers, prompts and
subscribers. All topics share one pool of feeds: every topic scores every
article. The pipeline reads every table row below
(`| Slug | Name | Subject | Division | Active | Replaces |`).

- **Slug**: the directory under `config/topics/` that holds the topic's files,
  and the topic's address in the reader site. It is how the database knows the
  topic: renaming it in this file alone creates a new, empty topic. Rename a
  slug only together with a migration in `db/` that updates `topics.slug`.
  Slugs follow the name: `autonomous-systems-marine` for "Autonomous Systems -
  Marine".
- **Name**: shown in the front-ends and in the email header.
- **Subject**: start of the email subject, followed by the week number and the
  headline, e.g. "Autonomous Systems Digest, week 47: …".
- **Division**: the TNO DSS division whose business developers read the topic:
  a slug from `divisions.md`. Leave it empty for a topic for all of DSS. The
  front-ends show the topics grouped per division.
- **Active**: `yes` or `no`. An inactive topic is not scored, written or sent;
  its history is kept.
- **Replaces**: the slugs (comma-separated) of inactive topics whose readers
  moved to this one, or empty. The editor then also skips the stories of
  their editions of the past 4 weeks. Another topic's editions are never
  shown, so only an inactive predecessor can be named here.

Configuration has three layers, from general to specific:

1. **Shared** (`config/`): TNO Defence, Safety & Security as a whole.
   `context.md` (DSS, its divisions, markets), `prompts/triage.md` and
   `prompts/digest.md`, and `feeds.md` with generic defence news feeds.
2. **Division** (`config/divisions/<division>/`, optional even when the topic
   has a division): the readers, capabilities and focus of one DSS division,
   shared by its topics.
3. **Topic** (`config/topics/<slug>/`): the topic's own focus.

Each division and topic directory can contain:

- `context.md`: the division's or topic's focus (required for a topic). The
  prompts get the shared context, then the division's, then the topic's
  (`{{context}}`).
- `triage.md` (optional): an own scoring prompt, including its tag list.
- `digest.md` (optional): an own digest prompt.
  For both prompts the most specific one is used: the topic's, else the
  division's, else the shared one in `config/prompts/`.
- `feeds.md` (optional): extra feeds, same table format as `config/feeds.md`.
  They are added to the shared pool, so other topics score them too.

Autonomous Systems was the first, all-domain digest (until November 2026). It
is kept inactive so its editions stay in the archive.

| Slug | Name | Subject | Division | Active | Replaces |
|------|------|---------|----------|--------|----------|
| autonomous-systems | Autonomous Systems | Autonomous Systems Digest | asds | no | |
| autonomous-systems-marine | Autonomous Systems - Marine | Autonomous Systems - Marine | asds | yes | autonomous-systems |
| autonomous-systems-landmacht | Autonomous Systems - Landmacht | Autonomous Systems - Landmacht | asds | yes | autonomous-systems |
| autonomous-systems-luchtmacht | Autonomous Systems - Luchtmacht | Autonomous Systems - Luchtmacht | asds | yes | autonomous-systems |
| modelling-simulation | Modelling & Simulation | Modelling & Simulation | asds | yes | |
| navigation-pnt | Navigation & PNT | Navigation & PNT | asds | yes | |
| unmanned-systems-c2 | Unmanned Systems C2 | Unmanned Systems C2 | asds | yes | |
| isr | ISR | ISR | asds | yes | |
| decision-support | Decision Support | Decision Support | asds | yes | |
| ai-for-defence | AI for Defence | AI for Defence | asds | yes | |
