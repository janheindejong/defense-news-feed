#!/usr/bin/env bash
# Back up data/news.db to data/backups/ and keep the newest KEEP backups.
# Uses SQLite's online backup, so it's safe while the pipeline is running.
#
# These backups are on the same SD card/SSD as the database. Copy data/backups/
# to another machine now and then (see deploy/README.md).
set -euo pipefail

cd "$(dirname "$0")/.."
KEEP=8
mkdir -p data/backups

target="data/backups/news-$(date +%Y%m%d-%H%M%S).db"
sqlite3 data/news.db ".backup '$target'"
gzip "$target"
echo "Backed up to $target.gz"

ls -1t data/backups/news-*.db.gz | tail -n +$((KEEP + 1)) | xargs -r rm --
