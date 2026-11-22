# Deploying to the Raspberry Pi

The pipeline runs on the Pi as three systemd timers, and the two web sites as
services:

| Timer | When (Amsterdam time) | Runs |
|---|---|---|
| `defense-news-collect` | 00:15, 06:15, 12:15, 18:15 | `run_pipeline.py daily`: fetch → triage → extract → summarize |
| `defense-news-weekly` | Monday 07:00 | `run_pipeline.py weekly`: summarize → digest → email |
| `defense-news-backup` | Sunday 03:30 | `deploy/backup.sh`: backup of `news.db` and `telemetry.db`, keeps the newest 8 of each |

| Service | Port | Site |
|---|---|---|
| `defense-news-reader` | 8000 | Reader site, `http://<pi>.local:8000` (no login) |
| `defense-news-admin` | 8010 | Admin site, `http://<pi>.local:8010` (login: the password `ADMIN_PASSWORD` in `.env`) |

Both use plain HTTP. The reader site is public: the router forwards port 8000
to the Pi, so readers reach it from the internet by the home connection's
public IP address. Never forward port 8010: the admin password is sent
unencrypted, so the admin site stays on the home network.

Put the reader's public address in `.env` as `READER_URL` (for example
`READER_URL=http://<public-ip>:8000`). The email then links articles through
the reader, so clicks are counted, and gets a "Lees online" link. Without it,
the email links straight to the publishers. To keep your own visits out of
the numbers, open `<reader>/niet-meetellen` once in each of your browsers.

All timers catch up on missed runs after the Pi was off. Pipeline jobs never
run at the same time (they share a lock file). Failed runs email `ADMIN_EMAIL`.

## Requirements

- Raspberry Pi OS (Bookworm or newer), 64-bit recommended, with network access.
- SSH access from your PC, e.g. `ssh pi@raspberrypi.local`.
- A good SD card, or better, boot from a USB SSD: the database is written to
  every 6 hours.
- The Pi's clock synchronised (it is by default).

## First installation

On your PC, from the project directory:

```bash
# 1. Copy the code (not the database, .venv or .env)
deploy/sync.sh pi@raspberrypi.local

# 2. Copy the secrets once
scp .env pi@raspberrypi.local:defense-news/.env

# 3. Optional: take the current database along, so history and recipients are kept.
#    Skip this to start with an empty database on the Pi.
scp data/news.db pi@raspberrypi.local:defense-news/data/news.db
```

Then on the Pi:

```bash
ssh pi@raspberrypi.local
cd defense-news
deploy/install.sh
```

`install.sh` installs `python3-venv` and `sqlite3`, creates the virtualenv with
the exact package versions from `requirements.lock`, creates or migrates the
database with `db/migrate.sh`, and installs and starts the timers.

Test it once by hand:

```bash
sudo systemctl start defense-news-collect.service   # takes a few minutes
deploy/status.sh
.venv/bin/python run_pipeline.py weekly --dry-run   # writes data/digests/digest-N.html
.venv/bin/python run_pipeline.py --stage email --to you@example.com
```

## Updating

On your PC:

```bash
deploy/sync.sh pi@raspberrypi.local
ssh pi@raspberrypi.local 'cd defense-news && deploy/install.sh'
```

`install.sh` is safe to re-run: it updates packages, applies new `db/*.sql`
files (after a backup) and reloads the units. Prompt, feed and context changes
in `config/` take effect at the next run; no restart needed.

## Day to day

```bash
sudo systemctl restart defense-news-reader defense-news-admin   # restart the web sites
journalctl -u defense-news-reader -u defense-news-admin -n 50   # their logs
```

```bash
deploy/status.sh                                   # timers, recent runs, digests
journalctl -u defense-news-collect --since today   # logs of the collection runs
journalctl -u defense-news-weekly -n 100           # logs of the last weekly run
sudo systemctl start defense-news-weekly.service   # send the digest now
sudo systemctl disable --now defense-news-weekly.timer   # pause the weekly email
```

Subscribers (table `recipients`) and their topics are managed on the admin site's Subscribers page (`web/admin`).
Without it, with sqlite3 (topic ids: `SELECT id, slug FROM topics;`):

```bash
sqlite3 data/news.db "INSERT INTO recipients (email, name) VALUES ('name@tno.nl', 'Name');"
sqlite3 data/news.db "INSERT INTO subscriptions (recipient_id, topic_id) SELECT id, 1 FROM recipients WHERE email = 'name@tno.nl';"
sqlite3 data/news.db "UPDATE recipients SET active = 0 WHERE email = 'name@tno.nl';"
```

## Backups

Backups are in `data/backups/` on the Pi itself, so they don't survive a dead
SD card. Copy them to your PC now and then:

```bash
rsync -av pi@raspberrypi.local:defense-news/data/backups/ ~/defense-news-backups/
```

To restore: stop the timers, unpack a backup over `data/news.db`, start them again.
Likes, views and clicks (`data/telemetry.db`, written by the reader site)
restore the same way from a `telemetry-*.db.gz`, with `defense-news-reader`
stopped instead of the timers.

```bash
sudo systemctl stop defense-news-collect.timer defense-news-weekly.timer
gunzip -c data/backups/news-YYYYMMDD-HHMMSS.db.gz > data/news.db
rm -f data/news.db-wal data/news.db-shm
sudo systemctl start defense-news-collect.timer defense-news-weekly.timer
```

## Removing

```bash
sudo systemctl disable --now defense-news-collect.timer defense-news-weekly.timer defense-news-backup.timer
sudo rm /etc/systemd/system/defense-news-*
sudo systemctl daemon-reload
```
