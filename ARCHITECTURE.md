# Defense News Digest — Architecture

How the system works and why it is built this way, in plain words. For
running and changing it, see `CLAUDE.md` (commands, rules, gotchas),
`deploy/README.md` (the Raspberry Pi), `db/*.sql` (the schema) and `config/`
(feeds, context and prompts).

## Goal

Weekly Dutch-language email digests of defence news for the business
developers of TNO Defence, Safety & Security, one per **topic**. The current
topics are for the BD team of the Autonomous Systems & Decision Support
division: three per armed service (Autonomous Systems - Marine,
Autonomous Systems - Landmacht, Autonomous Systems - Luchtmacht) and six per subject (Modelling & Simulation, Navigation & PNT,
Unmanned Systems C2, ISR, Decision Support, AI for Defence). Readers also have
a website with the editions and the selected articles; an admin site manages
subscribers and runs.

## The pipeline as an office

The pipeline works like a small editorial office with four kinds of staff:

| Role | Is | Strength | Limit |
|---|---|---|---|
| **Secretary** | plain code, no AI | does exactly what it is told, tirelessly | understands nothing |
| **Intern** | Haiku | basic understanding, cheap, can read everything | judges quickly, from little |
| **Editor** | Sonnet | the widest knowledge and judgment | expensive: sees a lot, but reads little in full |
| **Editor-in-chief** | Opus | the deepest judgment, and the view across a division | the most expensive: sees plans and editions, not articles |

There is one editor per topic. Each knows only their own topic's context and
never sees the other topics' editions. There is one editor-in-chief per
division: the only one who sees all of a division's topics together.

**Every 6 hours (collect)**

1. The **secretary** collects all RSS feeds (shared and per topic) into one
   pool and drops items already seen.
2. The **intern** takes a first look at every new item, once per topic, with the TNO,
   division and topic context and the tag list at hand, but sees only the
   headline and the first lines of the feed's snippet, never the article.
   The intern gives a score (0–10), a one-line reason and tags, and marks a
   repeat of a story the topic already selected this week. Score 6 or more,
   and not a repeat, means selected for that topic.
3. The **secretary** fetches the full text of every article that at least one
   topic selected. About one in six fails (paywall, consent page); those stay
   in the pool with only their snippet.
4. The **intern** summarizes every downloaded article: a neutral, factual
   summary without any TNO or topic context, one per article and shared by
   all topics.
5. The **intern** takes a second look at every summarized article, once per
   topic, also for the topics that rejected it at the first look: same
   context, same scale, but now from the summary instead of the headline. The
   new score, reason and tags replace the first look's in the file (the first
   look is kept next to them for comparison), and the selection follows the
   new score: a topic can drop an article or pick it up. A repeat stays
   rejected.

**Monday morning (weekly), per topic and per division**

6. The **editor** plans the edition. On the desk: what this newsletter ran in
   the past 4 weeks, and every article the topic selected this week, each with
   the intern's score, reason and tags and the summary (or only the snippet).
   The editor finds the articles about the same event and chooses up to 3
   top stories, each one event: its sources (at most 4), at most one context
   article about a related event, and an angle. Then up to 6 short items. The
   editor can only name articles on the desk (the answer's schema lists their
   ids); the **secretary** still checks the plan.
7. The **editor-in-chief** reviews the plans of all of the division's topics
   together. On the desk: each topic's focus and plan (the sources with their
   summaries) and its other candidates in one line each. Rule: a story leads
   in at most one newsletter of the division, the one whose focus it fits
   best; elsewhere it becomes a short item or goes. It also splits bundled top
   stories and swaps in stronger ones. The **secretary** checks each plan like
   the editor's, and that no article leads in two topics; if the
   editor-in-chief's answer fails twice, the editors' own plans are used.
8. The **secretary** fetches the full texts of the top stories' sources and
   context articles. The **editor** writes the Dutch edition from the plan,
   the 4-week list and only the planned articles: those full texts, and the
   summaries of the short items. A top story's title links the source the
   editor picks as the main one; the other sources are linked in the text
   where they add a fact, the context article in one sentence. The
   **secretary** checks every link against the database, and that a top story
   links only its own articles.
9. The **editor-in-chief** reads the division's editions together, writes
   each headline (concrete, different from the others') and corrects names
   and terms written differently across them. The **secretary** applies a
   correction only where its text occurs and never in a link, and checks the
   corrected edition like a new one; if it fails, the edition keeps its text.
   What the editor-in-chief changed or noticed is filed with the edition
   (`digests.chief_notes`) and shown in the admin.
10. The **secretary** mails the edition to the topic's subscribers. A topic
   whose edition failed gets no email that week; the others are still sent,
   and the admin gets an alert.

**Always: the books.** The **secretary** files the tokens of every call the
intern, the editors and the editor-in-chief make (`llm_calls`), per stage
and per topic, also when the answer was rejected. `app/costs.py` prices them
with `config/prices.md`. A summary serves every topic, so its cost is shared
by the topics whose first look selected the article; an editor-in-chief's
call serves a division, so its cost is shared by the division's topics.

## Stages

| Stage | Who | Gets | Produces | Scope | Per week (Nov 2026) |
|---|---|---|---|---|---|
| fetch | secretary | all feed files | `articles` (title, URL, snippet) | shared | ~1,600–2,000 articles |
| triage | intern | context, tags, title + snippet, this week's selections | `article_topics` (score, reason, tags, duplicate, verdict) | per topic | every article × 9 topics, ~740 calls |
| extract | secretary | URLs of selected articles | `full_text` or `failed` | shared | ~370 tried, ~18% fail |
| summarize | intern | title + full text | `articles.summary` | shared | ~300 calls |
| rescore | intern | context, tags, title + summary | new score, reason, tags, verdict in `article_topics`; first look in `triage_*` | per topic | ~300 articles × 9 topics, ~250 calls |
| digest | editor, editor-in-chief | editor's plan: summaries; chief's review: all plans; write: plan + top stories' full texts; chief's check: all editions | `digests` (with `chief_notes`), `digest_articles` | per topic, chief per division | 2 calls × 9 topics + 2 per division |
| email | secretary | the draft and the subscribers | `sends` | per topic | 9 editions |

Every stage only processes rows still in the right state, so a crashed run
resumes where it stopped. All state is in one SQLite file, `data/news.db`.

## Decisions

**Weekly digest, collected every 6 hours.** RSS feeds list only their most
recent items (often 10–50), and busy feeds (Defence Industry Europe, Defense
News, UK Defence Journal) cover less than a day, so even a daily fetch would
miss articles. Collecting often also spreads triage over the week and keeps
each run small.

**Collection shared, judgment per topic.** Feeds, downloads and summaries are
done once; every topic scores every article in its own call with its own
context. Prompts stay independent and can be tuned per topic, and a topic can
be added or removed without touching the others. The price is that triage is
by far the largest number of AI calls.

**Cheap model wide, strong model narrow.** Haiku reads everything (headlines
for triage, full texts for summaries); Sonnet reads only the summaries of a
topic's selection and the full texts of its top stories (at most 3 × 5). The
plan call exists so Sonnet can choose the stories before it reads and writes.

**Two looks, one scale.** The first look is cheap but judges from a headline;
the second, from the summary, only covers the few hundred downloaded articles,
but for every topic and whatever their first score, so a topic gets a second
chance at an article another topic selected. Both use the same scoring rules
(`scoring.md`), so a change of score means the summary changed the judgment,
not the instructions. It adds about a quarter to the intern's work.

**Every AI call on the books, priced when shown.** The value of the digests
has to be defended in money, so each call's tokens are filed with its stage,
topic and the model that answered, and cache reads and writes are kept apart
because they're priced differently. Tokens are stored, not dollars: a price
change in `prices.md` then needs no migration. A summary's cost goes to the
topics that selected the article at the first look, the reason it was made;
one no topic claims stays "unassigned", so the topics add up to the bill.

**Prompts, feeds and context in Markdown, in three layers.** Non-developers can
edit them, and the feed and topic files are strict tables so they parse
safely. Context goes from general to specific (all of DSS, division, topic); a
layer knows only the layers above it, so what topics share is written once.

**No human approval, so the pipeline guards itself.** The digest goes out
automatically, so:

- a week with fewer than 3 candidates gets a short "quiet week" note instead
  of a padded digest;
- the output is validated (it starts with a headline and isn't too short or
  cut off), and
  every link must point to an article in the database, which catches
  invented links; top stories may only link articles whose full text was read;
- the `sends` table makes sure a re-run never emails anyone twice, and a week
  already sent is never rewritten. An edition counts as sent once anyone
  received it (`digests.sent_at`), the same for readers, likes, costs and the
  editor's "already covered" list;
- a failed run emails the admin, not the list; test sends go to one address;
- every digest is stored, so it can be reviewed afterwards.

**Internal recipients.** No unsubscribe link or marketing compliance. Each
recipient gets their own email, so addresses aren't visible to each other.

**Full texts stay internal.** They are used only for summaries and the digest;
the reader site and the emails show summaries and link to the publisher.

**Two separate web apps.** The Dutch reader site (no login) and the English
admin site (password) are separate apps, so access to each can be managed on
its own. Neither calls the AI or sends email; they share only the database
with the pipeline, so the parts can't break each other. The reader opens
`news.db` read-only; readers' likes go to a separate `telemetry.db`, set against
the triage tags in the admin to learn which kinds of news readers value.

**Views and clicks, counted anonymously.** To set reach against cost, the
reader files a view when an edition is opened and a click when an article
link is followed, from the site or the email, in `telemetry.db` (`digest_views`,
`article_clicks`). Email
links go through the reader's `/lees` redirect, so a click is counted
without a tracking pixel (Outlook blocks images anyway). Opening the email
itself isn't counted; "Lees online" brings readers to the site. A visitor is
the random `lezer` cookie, never a name or address, and nothing goes to third
parties. Mail scanners (Safe Links) follow every link right after a send,
and check a link again from several machines whenever someone opens it. On
the first send that made about 95 cookieless "visitors" for 6 people. So a
visitor that arrives without a cookie in a burst of new visitors and is done
within seconds is left out entirely when counting (`app/reach.py`, rules in
its docstring). So is a visitor whose only hit is one cookieless view of a
reader page: port scanners on the public address looked like a stream of
new Nieuwsbrieven visitors. A person counts from their second hit, when the
browser sends the cookie back; an edition view or a click from the email
counts at once. Nothing is deleted, so a better rule recounts the past too. The admin's Telemetry page answers four questions for
the last 7 days (or 4 or 12 weeks): what it cost, split over the intern, the
editors and the editor-in-chief; how many visitors, views and clicks the
whole site had per day; and which parts of the site were viewed. Below that
it sets cost per topic against its editions' reach: per edition and per click.
Views of the reader's own pages (Nieuwsbrieven, Artikelen, Uitleg) go to a
table of their own (`page_views`), by the same rules: they belong to no
topic, so they never count as reach of an edition.

**A Raspberry Pi is enough.** It only fetches pages, runs SQLite and calls an
API; the AI runs at Anthropic. systemd timers with `Persistent=true` catch up
runs missed while the Pi was off. The reader site is public, through a
forwarded router port, because its readers are at work; it has no login and
never shows full texts or unsent drafts. Its article list shows every scored
article, rejected ones too, so readers can see what the intern passed over. The admin site stays on the home
network: it has a password over plain HTTP. For admin access from outside,
use Tailscale rather than opening another port.
