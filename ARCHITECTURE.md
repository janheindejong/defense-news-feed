# Defense Autonomous Systems News Digest — Architecture

## Goal

An application that:

1. Scrapes RSS feeds and news sources about defense autonomous systems
2. Uses AI to select the most relevant articles
3. Downloads those articles and creates a summary
4. Emails the summary to a list of recipients

Requirements:

- A simple database for article text and headings
- A simple script that runs the pipeline
- AI prompts, feed URLs and context kept in separate Markdown files
- A front-end that shows articles, the latest summaries and the mailing list

## High-level shape

```
            ┌──────────── config/ (Markdown) ─────────────┐
            │ feeds.md topics.md divisions/ topics/ prompts│
            └───────────────┬─────────────────────────────┘
                            │ read at runtime
  cron ──► run_pipeline ──► [1 Fetch] → [2 Triage] → [3 Extract] → [4 Summarize] → [5 Email]
                            │              all stages read/write
                            ▼
                       SQLite (news.db)
                            ▲
                            │ read (+ edit mailing list)
                      Web front-end
```

The pipeline and the front-end only share the database. The front-end never
calls the AI and never sends email, so the two parts can't break each other.

## Stack

| Concern      | Choice                                                         | Why                                                                 |
|--------------|----------------------------------------------------------------|---------------------------------------------------------------------|
| Language     | Python                                                         | Best libraries for RSS and article extraction                       |
| RSS parsing  | `feedparser`                                                   | The standard library for this; handles RSS and Atom                 |
| Article text | `trafilatura`                                                  | Pulls the clean article body out of messy HTML                      |
| Database     | SQLite (plain SQL or SQLModel)                                 | One file, no server, plenty for this volume                         |
| AI           | Claude API: Haiku 5.5 for triage, Sonnet 5.5 for the digest    | Triage is many small, cheap calls; the digest is one quality call   |
| Email        | SMTP (or Resend / Postmark / SES) + HTML template              | Use a provider if deliverability matters                            |
| Front-end    | FastAPI + Jinja templates + HTMX                               | Server-rendered, no JS build step, still allows inline editing      |
| Scheduling   | systemd timers (or cron) on a Raspberry Pi                     | Daily collection run + weekly digest run                            |

Alternative: Streamlit is quicker to build for an internal-only dashboard, but
less flexible. FastAPI is the recommended choice.

## Pipeline stages

Each stage is **idempotent**: it only processes rows still in the right state.
If a run crashes, the next run resumes where it stopped.

1. **Fetch**
   - Read `config/feeds.md` plus each division's and topic's `feeds.md` and pull each feed.
   - Insert new items keyed on a normalized URL hash, so duplicates are skipped.
   - Status → `new`.

2. **Triage**
   - Send titles and RSS snippets of `new` items to Haiku in batches of about 20,
     together with the topic's context (shared, division, topic) and triage prompt (once per topic).
   - Haiku returns JSON per item: relevance score (0–10), reason, and tags
     (e.g. UAS, UUV, C-UAS, swarming, policy, contracts).
   - Items above a threshold → `selected`; the rest → `rejected`.
   - Scores are kept either way, so the threshold can be tuned later.

3. **Extract**
   - Download the full text of `selected` articles with trafilatura.
   - If extraction fails (paywall, JavaScript-only page), fall back to the RSS
     summary and flag the article.
   - Status → `extracted` or `failed`.

4. **Summarize**
   - *Per article:* a factual 4–6 sentence summary of each downloaded article
     (Haiku), stored on the article row and shared by all topics.
   - *Digest, per topic, two Sonnet calls:* a **plan** call sees the summary
     (or RSS snippet) of every article the topic selected this week and
     returns JSON: the week's themes, up to 3 top stories and 6 short items
     (with the ids of the articles about each), and at most 8 articles to read
     in full. A **write** call then gets that plan, those full texts and the
     summaries of the plan's other articles, and writes the newsletter.
     Top stories may only link to articles whose full text it read. Stored as
     a `digests` row with Markdown and rendered HTML; the run's stats keep the
     plan.

5. **Email**
   - Render the digest into an HTML email and send it to active recipients.
   - Log each send in `sends`, so a re-run never sends the same digest twice.

### CLI

```
run_pipeline.py daily                 # fetch → triage → extract
run_pipeline.py weekly                # summarize → email
run_pipeline.py --stage <name>        # run a single stage
  options: [--dry-run] [--no-email] [--to <address>]
```

Running one stage at a time makes tuning the prompts much easier. `--to` sends
the digest to a single address for testing.

## Topics

The pipeline writes several digests, one per **topic** (e.g. autonomous
systems, and neighbouring defence topics). Collection is shared, judgement is
per topic:

| Shared | Per topic |
|---|---|
| feeds, fetch, extract, per-article summary | context, triage prompt and tags, scores, duplicate detection, digest prompt, digests, subscribers |

Every active topic scores every fetched article in its own Haiku call, so the
prompts stay independent and can be tuned per topic. An article is downloaded
once if any topic selected it, and may appear in the digests of several topics.

## Data model (SQLite)

**divisions**
- `slug` (primary key), `name`, `position` (order in `config/divisions.md`)
- Synced from `config/divisions.md`; never deleted. The front-ends group the
  topics per division, in this order.

**topics**
- `id`, `slug` (unique), `name`, `subject`, `active`
- `division`: slug in `divisions`, or NULL for a topic for all of DSS
- Synced from `config/topics.md`, keyed by slug.

**sources**
- `id`, `name`, `url`, `type` (rss / scrape), `active`, `last_fetched_at`, `last_error`
- `topic_id`: set for feeds from a topic's own `feeds.md` (display only)
- Synced from the feed files, which stay the source of truth.

**articles**
- `id`, `source_id`, `url`, `final_url`, `url_hash` (unique), `title`, `published_at`
- `rss_summary`, `full_text`, `extract_error`, `extracted_at`
- `status`, the shared lifecycle: `new` (not scored by every topic yet) /
  `selected` (wanted by at least one topic) / `rejected` (by none) /
  `extracted` / `failed`
- `summary`, `fetched_at`

**article_topics**
- `article_id`, `topic_id`, `score` (0–10), `reason`, `tags` (JSON),
  `status` (`selected` / `rejected`), `duplicate_of`, `scored_at`
- `override` (`include` / `exclude`): manual decision from the admin site,
  wins over `status`.

**digests**
- `id`, `topic_id`, `created_at`, `period_start`, `period_end`
- `subject`, `body_md`, `body_html`, `model_used`
- `status` (`draft` / `sent`)

**digest_articles**
- `digest_id`, `article_id`, `position`
- Records which articles went into which digest.

**recipients**
- `id`, `email`, `name`, `active`, `created_at`

**subscriptions**
- `recipient_id`, `topic_id`: which recipients get which topic's digest.

**sends**
- `digest_id`, `recipient_id`, `sent_at`, `status`, `error`

**runs**
- `id`, `job`, `started_at`, `finished_at`, `status`, per-stage stats (JSON), `error`
- Shown in the admin site as "pipeline health".

## Configuration files (Markdown)

```
config/
  feeds.md                  # shared, generic defence feeds: name, URL, notes
  topics.md                 # one row per topic: slug, name, email subject, division, active
  divisions.md              # one row per DSS division: slug, name (headings in the front-ends)
  context.md                # shared context: TNO DSS, its divisions, markets
  divisions/<division>/     # optional layer shared by a division's topics (even when it is listed)
    context.md              # the division's readers, capabilities and focus
    tags.md                 # optional: the division's triage tag list
    triage.md, digest.md    # optional: replace the shared prompts (rarely needed)
    feeds.md                # optional extra feeds (join the shared pool)
  topics/<slug>/
    context.md              # the topic's focus (appended after shared and division)
    tags.md                 # optional: own tag list
    triage.md               # optional: own scoring prompt (rarely needed)
    digest.md               # optional: own digest prompt
    feeds.md                # optional extra feeds (join the shared pool)
  prompts/
    triage.md               # shared scoring instructions; {{tags}} from the nearest tags.md
    tags.md                 # shared, DSS-wide tag list
    digest_plan.md          # shared editor's step: choose the stories from the summaries
    digest.md               # shared tone, structure, language and length
    article_summary.md      # per-article summary instructions (neutral, shared by all topics)
```

The shared level is TNO Defence, Safety & Security as a whole, so a topic for
any DSS division can be added. The current topics are all in the Autonomous
Systems & Decision Support division (`divisions/asds/`): Autonomous Systems -
Marine, - Landmacht and - Luchtmacht (unmanned systems, one per armed service)
and Modelling & Simulation, Navigation & PNT, Unmanned Systems C2,
ISR, Decision Support and AI for Defence (one per subject, across
all services). They share the division's context, tag list and
unmanned feed searches, and differ only in their `context.md` and their extra
`feeds.md` (trade press and targeted Google News searches).

- Prompts use simple `{{placeholders}}` (`{{context}}`, `{{today}}`,
  `{{period}}`) that are filled at runtime.
- `{{context}}` is the shared `context.md`, then the division's, then the
  topic's own, so what all topics (or a division's topics) share is defined
  once and each topic only adds its focus. Prompts come from the most specific
  layer that has them.
- A layer knows only the layers above it: a topic never refers to other
  topics, and a division's context never refers to its topics or kinds of
  topics. A rule that holds for only some of a division's topics is repeated
  in each of them, so topics can be added or removed independently.
- The feed and topic files use a strict, parseable Markdown table, one row
  per entry, so non-developers can edit them safely.
- Secrets (API key, SMTP credentials) live in `.env`, never in Markdown files.

## Front-ends

Two separate FastAPI + Jinja + HTMX apps in `web/`, so access to each can be
managed separately. They share `web/common.py` (database access, filters,
templates, `web/static/`). Neither calls the AI or sends email itself.

**Reader site** "AI Nieuws Analist" (`web/reader`, Dutch, no login,
`news.db` opened read-only; its only write is a vote, into `votes.db`). Readers see a topic as a *nieuwsbrief* and each
sent digest as an *editie*; the word "digest" isn't used there.

1. **Nieuwsbrieven** (`/nieuwsfeeds`, a name kept from before; `/` redirects here): a card per feed
   (the whole card links to the feed) with its latest edition. Each feed has
   its own page (`/nieuwsfeeds/<slug>`, `/nieuwsfeeds/<slug>/<id>`) with its
   latest (or chosen) edition, newer/older links and the archive of editions.
   Drafts are never shown. Old `/digests` URLs redirect here.
   Below each edition a strip shows how much went into it: articles scanned
   (scored by the newsletter in the edition's period), selected (their
   summaries went to the plan), fully read (full texts given to the writing
   call; `digests.articles_read`, estimated for editions from before that
   column) and news sources (distinct sites, using the publisher in the title
   for unresolved Google News links).
   After each top story and short item is a like button (thumbs up, no thumbs
   down) with the number of readers who liked it (`app/votes.py`).
   Votes are anonymous (a random id in a `lezer` cookie, one vote per browser
   per article per topic, changeable) and go to a separate `data/votes.db`
   (schema in `db/votes/`), so the public site never needs write access to
   `news.db`. Liking is only on the site; the email has no like links. The
   admin's **Votes** page sets the
   votes against the triage tags of the voted articles (and how often each
   tag was in an edition), to learn which kinds of news readers like.
2. **Artikelen** (`/artikelen`): articles chosen by at least one topic, filterable by topic,
   tag, source, period, minimum score and title. Shows title, source, date,
   our summary, topic scores and tags, and links to the publisher. Never the
   full text (copyright).

**Admin site** (`web/admin`, English, a login page asking for the single
password `ADMIN_PASSWORD` from `.env`; the session cookie is signed with it):

1. **Dashboard:** per topic the last digest and its sends, scored and
   selected counts, subscribers; extraction failure rate; feeds with errors;
   recent runs. Buttons: run a collection now, dry-run a topic's digest, send
   the latest draft as a test to `ADMIN_EMAIL`. Jobs run `run_pipeline.py` in
   the background under the same `flock` as the timers. There is no button
   that emails the recipient list.
2. **Articles:** all articles incl. rejected; the detail page shows the full
   text and per topic score, reason and tags, with include / exclude
   overrides.
3. **Topics:** the topic's context, prompts, tags and extra feeds, read-only
   (edit the files in `config/`).
4. **Feeds**, **Digests** (with the email as sent and per-recipient sends),
   **Votes** (readers' votes per tag and per article) and **Recipients** (add, rename, (de)activate, subscriptions per topic).

Every write in the admin site is an HTMX request, and the app rejects writes
without the `HX-Request` header, so other sites can't use the browser's saved
login (CSRF).

## Project layout

```
defense-news/
  config/              # Markdown config files (see above)
  app/
    db.py              # schema + queries
    fetch.py
    triage.py
    extract.py
    summarize.py
    mailer.py
    votes.py           # readers' likes (thumbs up, data/votes.db)
    llm.py             # Claude client, prompt loading/templating, JSON parsing + retries
    pipeline.py        # orchestrates the stages — the "simple script"
  web/
    common.py          # shared: DB access, article filters, Jinja setup
    reader/app.py      # reader site (Dutch, read-only but for votes) + templates/
    admin/app.py       # admin site (password login) + jobs.py + templates/
    templates/         # shared base layout and macros
    static/            # style.css, htmx.min.js (vendored)
  db/
    001_init.sql ...   # numbered schema files of news.db
    votes/             # schema files of votes.db
    migrate.sh         # applies pending schema files with the sqlite3 tool
  deploy/
    install.sh         # install/update on the Raspberry Pi (see deploy/README.md)
    sync.sh            # copy code from the PC to the Pi
    status.sh, backup.sh
    systemd/           # timers and services
  data/
    news.db
  .env
```

## Decisions

| Topic       | Decision                              |
|-------------|---------------------------------------|
| Cadence     | Weekly digest                         |
| Recipients  | Internal stakeholders only            |
| Approval    | None — the digest is sent automatically |
| Hosting     | Raspberry Pi                          |

### Consequences of these decisions

**Weekly cadence, but collect several times a day.** RSS feeds only list their
most recent items (often 10–50). Some busy feeds (Defence Industry Europe,
Defense News, UK Defence Journal) cover less than a day, so even a daily fetch
would miss articles. The pipeline is split into two schedules:

| Schedule                  | Stages                   | Purpose                                   |
|---------------------------|--------------------------|-------------------------------------------|
| Every 6 hours             | fetch → triage → extract → summarize | Collect, score, download and summarise articles as they appear |
| Weekly (e.g. Mon 07:00)   | summarize → digest → email           | Write the digest for the past 7 days and send it               |

The CLI job keeps the name `daily` for the collection run; only the timer
interval changes. `summarize` writes the per-article summaries (Haiku, also
shown in the front-end); `digest` plans the newsletter from those summaries and
writes it from the full texts of the articles it picked (Sonnet, two calls).

The digest covers articles that were `extracted` between `period_start` and
`period_end` and haven't been used in an earlier digest.
To avoid repeating a story through a different article, the request also
lists what the feed's editions of the past four weeks covered (title, source,
summary), and the prompt only allows a follow-up on a substantial new
development. Spreading the triage
over the week also keeps each run small.

**No approval, so add safeguards.** Without a human check, the pipeline itself
has to catch bad output:

- **Minimum content check:** if fewer than N articles were selected (e.g. 3),
  send a short "quiet week" note or skip the send, rather than letting the
  model pad an empty digest.
- **Output validation:** check that the digest isn't empty, isn't cut off, and
  that every link in it matches an article in the database. That catches
  hallucinated links.
- **Send once:** the `sends` table guarantees a re-run never emails twice.
- **Failure alert:** if any stage fails, email the admin (you) instead of the
  list.
- **Test mode:** `--to me@example.com` sends the digest to one address only. Use
  it while tuning prompts.
- Digests are still stored (status `sent`), so you can review them afterwards
  in the front-end.

**Internal recipients.** No unsubscribe link or marketing compliance is needed.
For sending, either:

- your organization's SMTP relay (best deliverability; ask IT), or
- a Gmail / Microsoft 365 account with an app password.

Send one email per recipient (or use BCC), so addresses aren't exposed to
each other.

**Raspberry Pi hosting.** The Pi only fetches pages, runs SQLite and calls an
API; the AI runs at Anthropic, so a Pi 4 or 5 has plenty of power.

- **OS:** Raspberry Pi OS 64-bit (or Ubuntu Server ARM64). `lxml` and
  `trafilatura` install from prebuilt aarch64 wheels.
- **Python env:** a `venv` (or `uv`) in the project folder.
- **Scheduling:** cron entries (or systemd timers) for the daily and weekly runs.
  systemd timers have one advantage: with `Persistent=true`, a run missed while
  the Pi was off happens at the next boot.
- **Front-end:** `uvicorn` running as a systemd service, reachable on your LAN
  (e.g. `http://raspberrypi.local:8000`). For access from outside, use
  Tailscale rather than opening a port on your router.
- **SD-card wear and backups:** use a decent SD card or, better, a USB SSD.
  Back up `news.db` (and `votes.db`) weekly (`sqlite3 news.db ".backup ..."`) to another machine
  or cloud storage.
- **Logs:** write to `journald` (systemd) or rotating log files, so they can't
  fill the disk.
- **Clock:** make sure NTP is on (it is by default), so schedules and digest
  windows are correct.

## Other considerations

- **Sources:** many outlets have RSS (Breaking Defense, DefenseScoop, The War
  Zone, Naval News, C4ISRNET, …). Google News RSS search queries (e.g.
  `"loitering munition" OR "unmanned surface vessel"`) give broad coverage
  cheaply. Paywalled sites (e.g. Janes) will only yield headlines.
- **Legal and politeness:** send a proper User-Agent, rate-limit requests and
  respect robots.txt. Use full text only for internal summarization and link
  back to the original rather than republishing it.

## Build order

1. Database + fetch
2. Triage (tune the prompt on real data)
3. Extract
4. Summarize
5. Email (with test mode and safeguards)
6. Front-end (read-only first, then mailing-list editing)
7. Deploy to the Raspberry Pi: venv, systemd timers, web service, backups

The pipeline produces useful output from step 2 onward. Steps 1–6 can be built
and tested on your PC (WSL), and the project then copied to the Pi.
