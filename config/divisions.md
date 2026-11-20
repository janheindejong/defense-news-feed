# Divisions

The divisions of TNO Defence, Safety & Security. A topic belongs to one of
them (the Division column in `topics.md`) or to none (a topic for all of DSS).
The front-ends group the topics per division, in the order of this table. The
pipeline reads every table row below (`| Slug | Name |`).

- **Slug**: how `topics.md` refers to the division, and the name of its
  optional directory `config/divisions/<slug>/` (context, prompts, tags and
  feeds shared by the division's topics). Don't rename a slug that topics
  already use: the database refers to it.
- **Name**: shown as the heading above the division's topics in the front-ends.

A division stays listed here as long as a topic (active or not) refers to it.

| Slug | Name |
|------|------|
| emo | Electromagnetics & Military Operations |
| auw | Acoustics & Underwater Warfare |
| pmw | Protection, Munitions & Weapons |
| asds | Autonomous Systems & Decision Support |
| hoe | Human & Organisational Effectiveness |
