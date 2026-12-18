# Defense news digest

Weekly Dutch-language email digests for the business developers of TNO
Defence, Safety & Security (DSS), one per **topic**. The current topics cover
unmanned and autonomous systems for the BD team of the Autonomous Systems &
Decision Support division. Topics share feed collection and text
extraction; triage, digest and subscribers are per topic. Runs on
a Raspberry Pi with systemd timers. Design and decisions: `ARCHITECTURE.md`.
Deployment: `deploy/README.md`.

Pipeline (`app/pipeline.py`), state lives in SQLite `data/news.db`:

| Stage | Module | Does |
|---|---|---|
| fetch | `app/fetch.py` | Syncs `topics` from `config/topics.md` and `sources` from the feed files, stores new feed items (`status = new`) |
| triage | `app/triage.py` | Per topic, Haiku scores title + snippet in batches → `article_topics` (score, reason, tags, duplicate, `selected` / `rejected`); then sets the shared `articles.status` |
| extract | `app/extract.py`, `app/gnews.py` | Resolves Google News links, downloads text with trafilatura → `extracted` / `failed` |
| summarize | `app/summarize.py` | Haiku 4–6 sentence factual summary per article (input for the digest plan; also shown in the front-ends) |
| rescore | `app/rescore.py` | Per topic, Haiku scores every summarized article again from its summary (all of them, whatever the first score) → overwrites score, reason, tags and status in `article_topics`; the first look stays in `triage_score` / `triage_reason` / `triage_tags`; once per pair (`rescored_at`) |
| digest | `app/digest.py`, `app/chief.py` | All topics step by step: per topic a Sonnet plan from the summaries of all selected articles (themes, top stories as one event each with their sources and context, short items); per division the editor-in-chief (Opus) reviews all plans (a story leads in at most one topic); per topic Sonnet writes the edition from the plan and the top stories' full texts; per division Opus writes the headlines and corrects inconsistencies; validated, stored in `digests` (its notes in `chief_notes`) |
| email | `app/mailer.py` | Per topic, sends the latest draft digest to its `subscriptions` via SMTP, logs `sends` |

Every Claude call files its tokens in `llm_calls` (stage, topic, the model
that answered) through `llm.record_usage`, right after the response and before
the answer is checked, since rejected answers are billed too. A new stage needs
a migration: `llm_calls.stage` has a CHECK list. `app/costs.py`
prices them with `config/prices.md` (dollars per million tokens), sharing a
summary's cost over the topics that selected the article at the first look,
and an editor-in-chief's call (filed with its `division`, no topic) over the
division's active topics.
A new Claude call must file its usage the same way. The admin's **Telemetry**
page (7 days by default, or 4 or 12 weeks) shows the cost and its split per
office role and per step (`ROLE_STEPS` in `web/admin/app.py`: a new stage
goes there too), the whole reader site's unique visitors, views and clicks per day
(per week for the longer periods), the views per part of the site (editions,
Nieuwsbrieven, Artikelen, Uitleg), and cost against reach per topic
(`app/reach.py`, counting rules in its docstring; per feed is on the Feeds
page). Each topic page shows the same for its digests (drafts too: there is no
separate digests list) and where its money goes per office role. Unique
visitors are distinct `lezer` cookies (reach's `readers` for a topic: only its
editions), never added up over topics or days. The charts are drawn on the
server (`web/admin/charts.py`, `_charts.html`: SVG lines and HTML bars), no JS
library. The automatic-visitor rule runs in every reach query: keep it a
window over arrivals in time order, not a comparison of every pair (that made
the page take seconds on the Pi). The admin shows data, not
config: prompts and context are read in `config/`.

Jobs: `daily` = fetch → triage → extract → summarize → rescore (every 6 h on
the Pi); `weekly` = summarize → rescore → digest → email (Friday 07:00).

**The user talks about the pipeline as an office** (see "The pipeline as an
office" in `ARCHITECTURE.md`); use the same words back. The **secretary** is
plain code, no AI (fetch, extract, link checks in `digest.validate`, email). The
**intern** is Haiku (triage per topic = the first look, the per-article
summaries, rescore per topic = the second look). The **editor** is Sonnet, one
per topic (the digest's plan and write calls). The **editor-in-chief** is Opus,
one per division (`app/chief.py`: the review of all the division's plans and
the final check of its editions). So "the editor's desk" is what a
digest call gets in its request, and "filing" something means storing it in
the database. Keep that section up to date when a stage changes, and also the
reader's **Uitleg** page (`web/reader/templates/uitleg.html`), which tells the
same story to readers in plain Dutch.

## Commands

```bash
.venv/bin/pytest -q                                    # tests: fast, no network, no API calls
.venv/bin/python run_pipeline.py --stage triage        # one stage
.venv/bin/python run_pipeline.py daily
.venv/bin/python run_pipeline.py weekly --dry-run      # writes data/digests/digest-N.html, sends nothing
.venv/bin/python run_pipeline.py --stage email --to ADDRESS   # test send to one address only
.venv/bin/python run_pipeline.py --stage triage --topic SLUG  # one topic (triage, rescore, digest, email)
```

## Topics

- `config/topics.md` lists the topics (slug, name, email subject, division, active,
  replaces);
  `config/divisions.md` the DSS divisions (slug, name). A topic's division must
  be listed there (or empty, for all of DSS); both are synced to the database
  (`divisions`, `topics.division`), and both front-ends group the topics per
  division in that file's order.
  All active topics are for the same BD team (division `asds`), each with its
  own extra `feeds.md`. Three are per armed service: **Autonomous Systems -
  Marine**, **- Landmacht** and **- Luchtmacht** (slugs
  `autonomous-systems-marine` etc.: the name, slugified). Six are per subject,
  across all services: **Modelling & Simulation** (`modelling-simulation`),
  **Navigation & PNT** (`navigation-pnt`), **Unmanned Systems C2**
  (`unmanned-systems-c2`), **ISR** (`isr`),
  **Decision Support** (`decision-support`) and **AI for Defence**
  (`ai-for-defence`). The original all-domain `autonomous-systems` is
  inactive (history only).
- Config has three layers (`app/topics.py`): **shared** `config/` = all of DSS
  (its divisions, markets; generic defence feeds only), **division**
  `config/divisions/<division>/` (optional, even for a listed division: its readers,
  capabilities, focus) and **topic** `config/topics/<slug>/`.
  `{{context}}` = the `context.md` of each layer, general first (the topic's is
  required). Triage, rescore, the digest plan, the digest, the scoring rules
  and the tag list use the most specific `triage.md` / `rescore.md` /
  `digest_plan.md` / `digest.md` / `scoring.md` / `tags.md`: topic, else
  division, else `config/prompts/`. `scoring.md` (scale, rules, reason, tags)
  is filled in at `{{scoring}}` in both `triage.md` and `rescore.md`, so the two
  looks score alike; change the scale there. There is one generic triage,
  rescore, plan and digest prompt; a
  division's or topic's specifics go in its `context.md` (focus and scoring
  rules) and `tags.md` (the AS&DS topics have `config/divisions/asds/tags.md`).
  `{{topic}}` is the topic's name, `{{tags}}` the tag list.
- **A layer knows only the layers above it.** A topic never mentions other
  topics, and a division's `context.md` never mentions its topics (or kinds of
  topics): it holds only what is true for the whole division. Put a rule at the
  most general layer it holds for entirely; a rule for only some of a
  division's topics is repeated in each of those topics' `context.md`. This
  keeps topics independent, so one can be added or removed without editing
  the others. The one exception is the editor-in-chief (`app/chief.py`,
  prompts `chief_plan.md` / `chief_final.md`, overridable per division): it
  works at the division layer and sees all of its topics' plans and editions.
  The editors still never see each other's.
- Words: a **topic** (*onderwerp*) is a weekly digest; a **feed** is an RSS
  source (`feeds.md`). Use these in config, prompts and docs. (The reader site
  calls a topic a *nieuwsbrief*; its URLs still say `/nieuwsfeeds`.)
- Optional `feeds.md` in a division or topic directory adds feeds; they join
  the shared pool: **every topic scores every article**, and news relevant to several
  services may appear in several topics. `config/prompts/article_summary.md` is
  shared.
- `articles.status` is the shared lifecycle: `new` until every active topic
  scored it, `selected` once any topic selected it (or it was included by
  hand), `rejected` if none did, then `extracted` / `failed`. The per-topic
  verdict is `article_topics.status`; `article_topics.override`
  (`include` / `exclude`, set in the admin site) wins over it, so always test
  `COALESCE(override, status) IN ('selected', 'include')`.
- Renaming a slug in `topics.md` alone creates a new, empty topic (and
  deactivates the old one): rename it only together with a `db/` migration that
  updates `topics.slug` (see `db/005_rename_topic_slugs.sql`), and rename the
  directory under `config/topics/`.
- A new topic scores only articles fetched in the last `SCORE_WINDOW_DAYS`
  (8: a digest covers 7 days, plus a day of margin). An article can appear in the digests of several topics, but only once
  per topic.

Install dev dependencies with `.venv/bin/pip install -r requirements-dev.txt`.

## Front-ends

Two separate FastAPI + Jinja + HTMX apps (no JS build step; htmx is vendored
in `web/static/`). On the Pi they run as the services `defense-news-reader`
(port 8000) and `defense-news-admin` (port 8010), both plain HTTP. The reader
is open to the internet (the router forwards port 8000 to the Pi, so readers
at work reach it by the public IP address); the admin stays on the home network only.
Treat everything the reader serves as public, and never forward the admin's port:
its password would travel unencrypted.

```bash
.venv/bin/uvicorn web.reader.app:app --host 127.0.0.1 --port 8000   # Dutch reader site, no login
.venv/bin/uvicorn web.admin.app:app --host 127.0.0.1 --port 8001    # admin, password login
DEFENSE_NEWS_DB=/path/to/copy.db .venv/bin/uvicorn ...              # run against a copy
```

- The reader ("AI Nieuws Analist", Dutch) calls a topic a *nieuwsbrief*
  and a sent digest an *editie*; don't use the words "digest" or "feed" in its
  UI. Its URLs and code keep "nieuwsfeed" (`/nieuwsfeeds/<slug>`), so links
  already sent around keep working. It
  opens `news.db` read-only (`db.connect(readonly=True)`) and must never show
  `full_text` or unsent digests. Its `/artikelen` lists every article an
  active topic scored, rejected and excluded ones too, with the active
  topics' scores (chosen ones green and first; "Selectie" narrows it to the
  chosen, `verdict=selected`). Its only write
  route is `POST /leuk`: a reader's like (thumbs up; there is no thumbs down)
  on an article in a sent edition (`app/likes.py`), shown with the number of
  likes, stored in the separate `data/telemetry.db` so `news.db`
  stays read-only. Likes are anonymous (random id in the `lezer` cookie), need
  the `HX-Request` header, and are keyed per article *and topic*; the admin
  shows them per article, edition, topic and feed. Liking is only on the
  site, not in the email. The reader also files anonymous **views and clicks**
  in `telemetry.db` (`digest_views` and `article_clicks`, `app/events.py`): a view when an edition page opens,
  a click when someone follows an article link, which on the site and in the
  email goes through `/lees/<edition>/<article>` (it redirects to the URL from
  `digest_articles`, never one from the link). `?bron=email` marks the email's
  links. Views of its own pages (`/nieuwsfeeds`, `/artikelen` without the htmx
  filter requests, `/uitleg`) go to `page_views` instead (`track_page`), for
  the admin's Pages section. Not counted: bots, unsent (test) editions, and browsers that opted
  out at `/niet-meetellen` (the admin's own), and visitors `app/reach.py` leaves
  out when counting (mail-scanner bursts, and one-off cookieless hits on the
  reader's own pages: port scanners). The `lezer` cookie is set on the
  first view or click. Reader-only styles and script are in `web/static/reader.css`
  and `reader.js`. Its "Abonneren" button only opens an email (`mailto:` to
  `SUBSCRIBE_EMAIL` in `web/reader/app.py`) with the chosen feeds; the admin
  adds the subscriber by hand.
- The admin needs `ADMIN_PASSWORD` in `.env` (503 without); its login page asks
  only for that password and sets a session cookie signed with it.
  Every table sorts by clicking a column header (`web/static/admin.js`, in the
  browser: give a cell `data-sort` when its text doesn't sort right, mark a
  total row `class="total"`). The Articles list is sorted in the database
  instead, over all pages (see the shared article query below).
  Every write must be an HTMX request (`HX-Request` header, CSRF guard). Jobs
  started from the admin (`web/admin/jobs.py`) run `run_pipeline.py` under
  `flock` and log to `data/logs/`. Never add a job that emails the recipient
  list; the test send goes only to `ADMIN_EMAIL`.
- On phones (<= 720px) the reader's header is one slim row (logo, name, and
  icon buttons for "Abonneren" and light/dark) that scrolls away; the menu
  becomes tabs below it (`.phone-tabs` in `layout.html`), which stick to the
  top and which `reader.js` hides while scrolling down. There is deliberately
  nothing fixed at the bottom: Safari on iPhone has its address bar there.
  Static files are linked with `?v=<mtime>` (`asset_version` in
  `web/common.py`), so browsers fetch a changed file instead of a cached old
  copy; keep that for new static links.
- Both sites are light by default; the moon/sun button in the header switches to
  dark (`web/static/theme.js`, remembered per browser in localStorage, applied
  through `data-theme` on `<html>`). Dark colours are tokens under
  `:root[data-theme="dark"]` in `style.css`, not `prefers-color-scheme`.
- The shared article query and filters are in `web/common.py`
  (`find_articles`); keep both sites on it. Its search (`q`) matches title or
  summary (the feed's snippet when there is no summary). Both article lists sort in the database, over all pages: a column
  header (`sort_th` in `web/templates/macros.html`) links to the list in
  `common.ARTICLE_SORTS` order (`?sort=…&dir=…`), and the filters keep it
  (`#sort-state`). The reader sorts only on `READER_SORTS` (date, title,
  source, score: the best score among the verdicts matching the filters);
  readers' clicks and likes stay admin-only. On the reader's `/artikelen` a row
  shows only the chosen topics' scores and opens to the whole summary (or
  snippet), the tags (tag = filter link) and the other topics' scores; "Compact" /
  "Uitgebreid" closes or opens all rows, remembered per browser
  (`data-article-view` on `<html>`, `reader.js`).

## Services and timers (Raspberry Pi)

Production runs as systemd units defined in `deploy/systemd/`. They are
templates: `deploy/install.sh` replaces `@USER@` and `@DIR@` with the installing
user and the project directory (normally `~/defense-news`), copies them to
`/etc/systemd/system/` and enables the timers.

| Timer | Schedule (`Europe/Amsterdam`) | Starts service | Runs |
|---|---|---|---|
| `defense-news-collect.timer` | 00:15, 06:15, 12:15, 18:15 (± 5 min random delay) | `defense-news-collect.service` | `run_pipeline.py daily` |
| `defense-news-weekly.timer` | Friday 07:00 | `defense-news-weekly.service` | `run_pipeline.py weekly` (sends every topic to its subscribers) |
| `defense-news-backup.timer` | Sunday 03:30 | `defense-news-backup.service` | `deploy/backup.sh` (gzipped copies of `news.db` and `telemetry.db` in `data/backups/`, newest 8 of each kept) |

Two long-running services (no timer) serve the front-ends:

| Service | Runs | Port |
|---|---|---|
| `defense-news-reader.service` | `uvicorn web.reader.app:app` | 8000 |
| `defense-news-admin.service` | `uvicorn web.admin.app:app` | 8010 |

They listen on `0.0.0.0`, restart on failure, have the same sandbox as the
pipeline services, and are restarted by every `deploy/install.sh` run.
Pipeline jobs started from the admin site run inside the admin service, so
restarting it stops such a job.

How the services are set up:

- The pipeline and backup services are `Type=oneshot` services that run as the installing user, with the project
  directory as working directory and the virtualenv's Python. They only run
  when their timer (or `systemctl start`) triggers them; nothing runs
  permanently.
- All timers have `Persistent=true`: a run missed while the Pi was off happens
  at the next boot. The weekly digest is still sent only once per week, because
  the digest stage skips a week (from Friday 00:00, `digest.WEEK_START_DAY`)
  that was already sent.
- The two pipeline services wrap the command in
  `flock data/.pipeline.lock`, so collect and weekly never run at the same time
  (for example when both catch up after a boot); the second one waits.
- The pipeline services wait for `network-online.target` and have a 1-hour
  timeout (`TimeoutStartSec`).
- Sandboxing: `ProtectSystem=strict`, `ProtectHome=read-only`,
  `ReadWritePaths=<project>/data`, `NoNewPrivileges`, `PrivateTmp`. The jobs
  can only write to `data/`. Anything else that needs writing must go in
  `data/`, or the unit must be changed.
- Output goes to the journal; a failed pipeline run also emails `ADMIN_EMAIL`.

Useful commands on the Pi:

```bash
systemctl list-timers 'defense-news-*'                 # next and last runs
sudo systemctl start defense-news-collect.service      # run a collection now
journalctl -u defense-news-collect --since today       # logs
deploy/status.sh                                       # timers, web sites, recent runs, digests, article counts
sudo systemctl restart defense-news-reader defense-news-admin   # restart the web sites
journalctl -u defense-news-admin -n 50                 # web site logs
sudo systemctl disable --now defense-news-weekly.timer # pause the weekly email
```

After changing a unit file in `deploy/systemd/`, the user re-runs
`deploy/install.sh` on the Pi to install it and run `daemon-reload`. Check unit
syntax locally with `systemd-analyze verify` after filling in the placeholders.
Never start `defense-news-weekly.service` yourself: it emails everyone.

## Rules

- **Never send email to the recipient list.** Only use `--dry-run` or
  `--to <the user's own address>`, and only when asked. `weekly` without these
  flags emails everyone; never run it.
- **Don't read or print `.env`** (Anthropic API key, Gmail app password).
- **An edition is sent once anyone received it: test `digests.sent_at IS NOT
  NULL`**, never `status = 'sent'` or the `sends` table. A trigger on `sends`
  (`db/010_digests_sent_at.sql`) sets `sent_at` at the first successful send.
  The reader, likes, clicks, costs, the admin and "already covered" all use it.
  `digests.status` is the mailer's own bookkeeping: `sent` once every
  subscriber has it; a partly sent edition is a `draft` with a `sent_at` (the
  admin shows it as "partly sent").
- **Schema changes only through a new `db/NNN_*.sql` file** that ends with
  `PRAGMA user_version = NNN`, plus bumping `SCHEMA_VERSION` in `app/db.py`.
  `telemetry.db` (likes, views and clicks) has its own files in `db/telemetry/`
  and `TELEMETRY_SCHEMA_VERSION`; `db/migrate.sh` without arguments migrates
  both (and renames an old `data/votes.db` to `telemetry.db` first).
  Never create or alter tables from Python, and never edit an applied SQL file.
  The user applies migrations with `db/migrate.sh` (sqlite3 tool). `sqlite3` is
  not installed on the dev machine (WSL); apply with Python's `executescript`
  there, after backing up `data/news.db`.
- **Prompts, feeds and context are Markdown in `config/`**, not in code.
  `{{placeholders}}` are filled by `app/llm.render_prompt`; HTML comments are
  stripped. The allowed tags are parsed from the rendered triage or rescore
  prompt (`{{tags}}`, inside `{{scoring}}`, comes from the most specific `tags.md`).
- **The email is laid out like the reader's edition page** by
  `mailer.email_body`: it recognises the digest structure (lead, top stories
  with a title that links the main source and the other sources and context
  article linked in the text, then a labelled line such as "Waarom mogelijk
  relevant"; "Kort"; the editions of 24 Nov 2026 had an unlinked title) and writes tables with inline styles, since
  Outlook ignores most CSS. Keep both in step when the digest format changes.
  An unsent draft is rendered again with the current template when it is
  (test-)sent (`mailer.refresh_html`); a partly sent one keeps its HTML. With
  `READER_URL` in `.env` (the reader's public address), `refresh_html` also
  points the article links at the reader's `/lees` redirect and adds a "Lees
  online" link; without it, the email links straight to the publishers.
- **The digest is Dutch and short** (250–400 words, 3 top stories, at most 6
  short items). Triage reasons and article summaries are English.
- **Links in the digest come only from the database:** the model writes
  `[text](article:ID)`, `digest.validate` rejects anything else and inserts the
  real URLs. Keep that safeguard. Likewise, top stories may only link articles
  whose full text the writing call read (`full_texts`), and each top story
  only its own sources and context article (`check_story_links`). A top story
  in the plan is one event: up to `MAX_SOURCES` sources and at most one
  context article, all read in full; short items are written from their
  summaries. The reader's like button on a top story is for its first link
  (the title: the main source). The plan's schema
  (`digest.plan_schema`) allows only the candidates' ids, and `digest.parse_plan`
  checks ids (leaving out an unknown one) and counts.
- **One topic's failed digest doesn't stop the others' email:** `digest.run`
  raises `TopicsFailed`, the pipeline goes on to email with those topics
  skipped (their latest draft is an older one), then marks the run failed.
- **Python 3.11 compatible** (the Pi runs Raspberry Pi OS Bookworm): no PEP 701
  f-strings (reusing the outer quote inside `{}`), no 3.12+ stdlib features.
- **Models:** `claude-haiku-5-5` for triage, summaries and rescore, `claude-sonnet-5-5`
  (with `fallbacks="default"`) for the digest, `claude-opus-5-5` (same
  fallbacks) for the editor-in-chief. Read the claude-api skill before
  changing API code.
- Commit only when asked. New dependencies go in `requirements.txt` and, with
  exact versions, in `requirements.lock` (`pip freeze`).

## Gotchas

- Google News links (`news.google.com/rss/articles/...`) are resolved through
  undocumented Google internals (`app/gnews.py`), needing consent cookies from
  the EU. A sudden rise in `failed` articles with "no decoding parameters" or
  "unexpected batchexecute response" means Google changed something.
- Re-running `weekly` in the same week replaces an unsent digest but never one
  that has been (partly) sent; see `digest.already_sent_this_week`.
- No story twice: the digest request starts with the articles of the topic's
  sent editions of the past 28 days (`digest.previous_articles`), and
  `config/prompts/digest.md` tells the model not to repeat them unless there's
  a substantial new development. The topics in its **Replaces** column
  (`topics.md`; only inactive ones, so active topics stay independent) count
  too: the three service topics replace `autonomous-systems`. No other topic's
  editions are ever on an editor's desk (only the editor-in-chief's, for its
  division). Articles already in a topic's edition are
  also never candidates again for that topic.
- Timestamps are ISO-8601 UTC text (`2026-11-01T06:00:00Z`); use `db.utc_now()`
  and `db.to_iso()`.
- Feeds in `config/feeds.md` are keyed by URL: changing a URL deactivates the
  old source and creates a new one.
- Tuning triage: reset scores on a copy of the database
  (`UPDATE articles SET status = 'new' WHERE status IN ('selected', 'rejected')`)
  and re-run, rather than on the live data. To redo the second look on a copy,
  first put the first look back:
  `UPDATE article_topics SET score = triage_score, reason = triage_reason, tags = triage_tags, status = CASE WHEN triage_score >= 6 AND duplicate_of IS NULL THEN 'selected' ELSE 'rejected' END, triage_score = NULL, triage_reason = NULL, triage_tags = NULL, rescored_at = NULL WHERE rescored_at IS NOT NULL`.
