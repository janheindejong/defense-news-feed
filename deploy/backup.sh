#!/usr/bin/env bash
# Back up data/news.db and data/telemetry.db to data/backups/ and keep the newest
# KEEP backups of each.
# Uses SQLite's online backup, so it's safe while the pipeline is running.
#
# These backups are on the same SD card/SSD as the database. Copy data/backups/
# to another machine now and then (see deploy/README.md).
set -euo pipefail

cd "$(dirname "$0")/.."
KEEP=8
mkdir -p data/backups

stamp=$(date +%Y%m%d-%H%M%S)
for name in news telemetry; do
    [[ -f "data/$name.db" ]] || continue  # telemetry.db exists once db/migrate.sh created it
    target="data/backups/$name-$stamp.db"
    sqlite3 "data/$name.db" ".backup '$target'"
    gzip "$target"
    echo "Backed up to $target.gz"
    ls -1t data/backups/"$name"-*.db.gz | tail -n +$((KEEP + 1)) | xargs -r rm --
done
