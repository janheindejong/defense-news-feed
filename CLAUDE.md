# Defense news digest

Weekly Dutch-language email digest on defence autonomous and unmanned systems
for the business development team of TNO's Autonomous Systems division. Runs on
a Raspberry Pi with systemd timers. Design and decisions: `ARCHITECTURE.md`.
Deployment: `deploy/README.md`.

Pipeline (`app/pipeline.py`), state lives in SQLite `data/news.db`:

| Stage | Module | Does |
|---|---|---|
| fetch | `app/fetch.py` | Syncs `sources` from `config/feeds.md`, stores new feed items (`status = new`) |
| triage | `app/triage.py` | Haiku scores title + snippet in batches → `selected` / `rejected`, tags, duplicates |
| extract | `app/extract.py`, `app/gnews.py` | Resolves Google News links, downloads text with trafilatura → `extracted` / `failed` |
| summarize | `app/summarize.py` | Haiku 2–3 sentence summary per article (for the front-end) |
| digest | `app/digest.py` | Sonnet writes the weekly digest from full texts, validated, stored in `digests` |
| email | `app/mailer.py` | Sends the latest draft digest per recipient via SMTP, logs `sends` |

Jobs: `daily` = fetch → triage → extract → summarize (every 6 h on the Pi);
`weekly` = summarize → digest → email (Monday 07:00).

## Commands

```bash
.venv/bin/pytest -q                                    # tests: fast, no network, no API calls
.venv/bin/python run_pipeline.py --stage triage        # one stage
.venv/bin/python run_pipeline.py daily
.venv/bin/python run_pipeline.py weekly --dry-run      # writes data/digests/digest-N.html, sends nothing
.venv/bin/python run_pipeline.py --stage email --to ADDRESS   # test send to one address only
```

Install dev dependencies with `.venv/bin/pip install -r requirements-dev.txt`.

## Services and timers (Raspberry Pi)

Production runs as systemd units defined in `deploy/systemd/`. They are
templates: `deploy/install.sh` replaces `@USER@` and `@DIR@` with the installing
user and the project directory (normally `~/defense-news`), copies them to
`/etc/systemd/system/` and enables the timers.

| Timer | Schedule (`Europe/Amsterdam`) | Starts service | Runs |
|---|---|---|---|
| `defense-news-collect.timer` | 00:15, 06:15, 12:15, 18:15 (± 5 min random delay) | `defense-news-collect.service` | `run_pipeline.py daily` |
| `defense-news-weekly.timer` | Monday 07:00 | `defense-news-weekly.service` | `run_pipeline.py weekly` (sends to all recipients) |
| `defense-news-backup.timer` | Sunday 03:30 | `defense-news-backup.service` | `deploy/backup.sh` (gzipped copies in `data/backups/`, newest 8 kept) |

How the services are set up:

- `Type=oneshot` services that run as the installing user, with the project
  directory as working directory and the virtualenv's Python. They only run
  when their timer (or `systemctl start`) triggers them; nothing runs
  permanently.
- All timers have `Persistent=true`: a run missed while the Pi was off happens
  at the next boot. The weekly digest is still sent only once per week, because
  the digest stage skips a week that was already sent.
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
deploy/status.sh                                       # timers, recent runs, digests, article counts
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
- **Schema changes only through a new `db/NNN_*.sql` file** that ends with
  `PRAGMA user_version = NNN`, plus bumping `SCHEMA_VERSION` in `app/db.py`.
  Never create or alter tables from Python, and never edit an applied SQL file.
  The user applies migrations with `db/migrate.sh` (sqlite3 tool). `sqlite3` is
  not installed on the dev machine (WSL); apply with Python's `executescript`
  there, after backing up `data/news.db`.
- **Prompts, feeds and context are Markdown in `config/`**, not in code.
  `{{placeholders}}` are filled by `app/llm.render_prompt`; HTML comments are
  stripped. The triage tag list is parsed from `config/prompts/triage.md`.
- **The digest is Dutch and short** (250–400 words, 3 top stories, at most 6
  short items). Triage reasons and article summaries are English.
- **Links in the digest come only from the database:** the model writes
  `[text](article:ID)`, `digest.validate` rejects anything else and inserts the
  real URLs. Keep that safeguard.
- **Python 3.11 compatible** (the Pi runs Raspberry Pi OS Bookworm): no PEP 701
  f-strings (reusing the outer quote inside `{}`), no 3.12+ stdlib features.
- **Models:** `claude-haiku-5-5` for triage and summaries, `claude-sonnet-5-5`
  (with `fallbacks="default"`) for the digest. Read the claude-api skill before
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
- Timestamps are ISO-8601 UTC text (`2026-11-01T06:00:00Z`); use `db.utc_now()`
  and `db.to_iso()`.
- Feeds in `config/feeds.md` are keyed by URL: changing a URL deactivates the
  old source and creates a new one.
- Tuning triage: reset scores on a copy of the database
  (`UPDATE articles SET status = 'new' WHERE status IN ('selected', 'rejected')`)
  and re-run, rather than on the live data.
