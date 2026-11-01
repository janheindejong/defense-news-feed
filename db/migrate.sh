#!/usr/bin/env bash
# Create the database or apply pending schema files, using the sqlite3 tool.
#
#   db/migrate.sh                 # data/news.db
#   db/migrate.sh path/to/other.db
#
# Each db/NNN_*.sql file ends with "PRAGMA user_version = NNN". Files numbered
# above the database's current user_version are applied in order. An existing
# database is backed up first.
set -euo pipefail

cd "$(dirname "$0")/.."
DB="${1:-data/news.db}"

if ! command -v sqlite3 >/dev/null; then
    echo "sqlite3 not found; install it with: sudo apt install sqlite3" >&2
    exit 1
fi

current=0
[[ -f "$DB" ]] && current=$(sqlite3 "$DB" "PRAGMA user_version;")

pending=()
for file in db/[0-9][0-9][0-9]_*.sql; do
    version=$((10#$(basename "$file" | cut -c1-3)))
    (( version > current )) && pending+=("$file")
done

if (( ${#pending[@]} == 0 )); then
    echo "$DB is up to date (schema version $current)."
    exit 0
fi

if [[ -f "$DB" ]]; then
    backup="${DB%.db}-backup-v${current}-$(date +%Y%m%d-%H%M%S).db"
    sqlite3 "$DB" ".backup '$backup'"
    echo "Backed up $DB to $backup"
else
    mkdir -p "$(dirname "$DB")"
    echo "Creating $DB"
fi

for file in "${pending[@]}"; do
    expected=$((10#$(basename "$file" | cut -c1-3)))
    echo "Applying $file"
    sqlite3 -bail "$DB" < "$file" >/dev/null
    actual=$(sqlite3 "$DB" "PRAGMA user_version;")
    if (( actual != expected )); then
        echo "$file left the database at version $actual, expected $expected; stopping." >&2
        exit 1
    fi
done

echo "$DB is now at schema version $(sqlite3 "$DB" "PRAGMA user_version;")."
