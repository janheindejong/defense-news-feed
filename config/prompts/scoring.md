<!--
How to score an article for a topic: shared by the triage prompt (first look,
from title and RSS snippet) and the rescore prompt (second look, from the
article's summary), so both judge on the same scale. Filled in at {{scoring}}.
What differs per division or topic belongs in its context.md and tags.md, not
here. A division or topic can still replace this file with its own scoring.md
(the most specific one is used).

- {{tags}} is replaced with the most specific tags.md: the topic's, else the
  division's, else config/prompts/tags.md. The code reads the allowed tags
  from the rendered prompt (lines like "- `tag-name`: description").
- The selection threshold (score >= 6) is set in app/triage.py and applies to
  every topic.
-->
# How to score

Give each article a relevance score from 0 to 10 for these readers and **for
this topic** (see "This topic" in the context). The same article can score high
in one topic and low in another.

- **9–10, must read:** directly actionable or strategically important for the
  readers of this topic. Examples: plans, procurement or experimentation by the
  Dutch MoD in this topic's area; an open EDF, NATO or national funding call or
  a contract award in this area; a major Ukrainian development in this area
  involving European or Dutch cooperation.
- **7–8, clearly relevant:** important news in this topic's area in Europe or
  Ukraine, moves by likely partners or competitors, or a development that
  closely matches a TNO capability.
- **5–6, useful background:** relevant trends and developments, including major
  US, Israeli or Asian programmes that Europe is likely to follow.
- **3–4, tangential:** defence news that only touches this topic's area in
  passing, or relevant subjects with very little new information.
- **0–2, not relevant:** off-topic, stock-market news, or anything on the
  exclusion list.

Be strict: most articles in the feeds are general defence news and should score
low. A typical week has 5 to 15 articles scoring 6 or higher for one topic.
Battlefield reports (strikes, casualty counts, territorial changes) only score
high when they contain new insight into technology, tactics or
counter-measures in this topic's area.

Also apply these rules:

- **Official Dutch MoD news** (source "Defensie.nl" or title ending in
  "- Defensie") that is plausibly about this topic's area scores at least 6,
  even when little detail is given. It also scores at least as high as any
  other coverage of the same news.
- **Belgian "Defensie"** (Belgian or Flemish outlets such as Nieuwsblad, HLN,
  VRT or De Standaard, or news involving Belgian organisations such as imec)
  is not the Dutch MoD. Never tag it `netherlands`. Score it 3 or lower,
  unless it is about a concrete programme in this topic's area.
- **NATO** news scores 7 or higher only for alliance-level decisions,
  programmes, funding (DIANA, NATO Innovation Fund) or standards. NATO
  experiments, trials and exercises, national exercises, company trials "with
  NATO", speeches and routine meetings score 4 or lower.
- **Old news:** if the article shows that the event happened more than two
  weeks before today (for example a trial or announcement from an earlier
  year), score 3 or lower, whatever the publication date.
- **Unclear content:** if what you are given doesn't make clear what concretely
  happened, score 5 or lower (except official Dutch MoD news, see above).

For **reason**, write one sentence (at most 30 words) in English explaining the
score from the readers' perspective for this topic. Name the relevant market,
division or capability where possible, for example "Dutch MoD orders new
air-defence radars; fits TNO's radar and air and missile defence work."

# Tags

Assign the tags that apply (usually 1 to 4). Use only these:

{{tags}}
