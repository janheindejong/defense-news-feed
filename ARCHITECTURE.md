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
            │ feeds.md  context.md  prompts/*.md          │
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
   - Read `config/feeds.md` and pull each feed.
   - Insert new items keyed on a normalized URL hash, so duplicates are skipped.
   - Status → `new`.

2. **Triage**
   - Send titles and RSS snippets of `new` items to Haiku in batches of about 20,
     together with `context.md` and `prompts/triage.md`.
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
   - *Per article:* a 2–3 sentence summary for each article, stored on the
     article row (Haiku or Sonnet).
   - *Digest:* one Sonnet call takes the per-article summaries and writes the
     newsletter (themes, top stories, links). Stored as a `digests` row with
     Markdown and rendered HTML.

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

## Data model (SQLite)

**sources**
- `id`, `name`, `url`, `type` (rss / scrape), `active`, `last_fetched_at`
- Synced from `feeds.md`, which stays the source of truth.

**articles**
- `id`, `source_id`, `url`, `url_hash` (unique), `title`, `published_at`
- `rss_summary`, `full_text`
- `status` (`new` / `selected` / `rejected` / `extracted` / `failed`)
- `relevance_score`, `relevance_reason`, `tags` (JSON)
- `summary`, `fetched_at`

**digests**
- `id`, `created_at`, `period_start`, `period_end`
- `subject`, `body_md`, `body_html`, `model_used`
- `status` (`draft` / `sent`)

**digest_articles**
- `digest_id`, `article_id`, `position`
- Records which articles went into which digest.

**recipients**
- `id`, `email`, `name`, `active`, `created_at`

**sends**
- `digest_id`, `recipient_id`, `sent_at`, `status`, `error`

**runs** (optional, but useful)
- `id`, `started_at`, `finished_at`, per-stage counts, errors
- Shown in the UI as a "pipeline health" panel.

## Configuration files (Markdown)

```
config/
  feeds.md              # one entry per feed: name, URL, optional notes/weight
  context.md            # who the readers are, what "relevant" means, topics to favor or exclude
  prompts/
    triage.md           # scoring instructions + required JSON output format
    article_summary.md  # per-article summary instructions
    digest.md           # tone, structure and length of the newsletter
```

- Prompts use simple `{{placeholders}}` (`{{context}}`, `{{articles}}`,
  `{{date_range}}`) that are filled at runtime.
- `context.md` is injected into every prompt, so "what we care about" is
  defined in one place.
- `feeds.md` uses a strict, parseable format (a Markdown list or table, one feed
  per row), so non-developers can edit it safely.
- Secrets (API key, SMTP credentials) live in `.env`, never in Markdown files.

## Front-end pages

1. **Dashboard:** latest digest rendered, plus stats from the last run
   (fetched / selected / failed).
2. **Articles:** filterable table by date, source, score, tag and status. A
   detail view shows full text, the AI's reason and the summary, with a manual
   include / exclude override.
3. **Digests:** history of past digests; open any one to see what was sent.
4. **Mailing list:** add, remove and deactivate recipients.
5. *(Optional)* **Run now / Send test email** button that starts the pipeline as
   a subprocess.

Protect the front-end with basic auth even if it's internal only, because it
holds an email list.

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
    llm.py             # Claude client, prompt loading/templating, JSON parsing + retries
    pipeline.py        # orchestrates the stages — the "simple script"
  web/
    main.py            # FastAPI routes
    templates/         # Jinja templates
  db/
    001_init.sql ...   # numbered schema files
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
interval changes. `summarize` writes the short per-article summaries (Haiku,
shown in the front-end); `digest` writes the newsletter from the full article
texts (Sonnet).

The digest covers articles that were `extracted` between `period_start` and
`period_end` and haven't been used in an earlier digest. Spreading the triage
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
  Back up `news.db` weekly (`sqlite3 news.db ".backup ..."`) to another machine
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
