#!/usr/bin/env bash
# Create the databases or apply pending schema files, using the sqlite3 tool.
#
#   db/migrate.sh                                    # data/news.db (db/*.sql) and data/telemetry.db (db/telemetry/*.sql)
#   db/migrate.sh path/to/other.db                   # another copy of news.db
#   db/migrate.sh path/to/telemetry.db db/telemetry  # another copy of telemetry.db
#
# Each NNN_*.sql file ends with "PRAGMA user_version = NNN". Files numbered
# above the database's current user_version are applied in order. An existing
# database is backed up first.
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v sqlite3 >/dev/null; then
    echo "sqlite3 not found; install it with: sudo apt install sqlite3" >&2
    exit 1
fi

migrate() {
    local DB="$1" DIR="$2" current file version expected actual backup
    local pending=()
    current=0
    [[ -f "$DB" ]] && current=$(sqlite3 "$DB" "PRAGMA user_version;")

    for file in "$DIR"/[0-9][0-9][0-9]_*.sql; do
        version=$((10#$(basename "$file" | cut -c1-3)))
        (( version > current )) && pending+=("$file")
    done

    if (( ${#pending[@]} == 0 )); then
        echo "$DB is up to date (schema version $current)."
        return 0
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
            return 1
        fi
    done

    echo "$DB is now at schema version $(sqlite3 "$DB" "PRAGMA user_version;")."
}

if (( $# )); then
    migrate "$1" "${2:-db}"
else
    migrate data/news.db db
    # telemetry.db was called votes.db until schema version 3: rename it once.
    if [[ -f data/votes.db && ! -e data/telemetry.db ]]; then
        echo "Renaming data/votes.db to data/telemetry.db"
        for suffix in "" -wal -shm; do
            if [[ -e "data/votes.db$suffix" ]]; then mv "data/votes.db$suffix" "data/telemetry.db$suffix"; fi
        done
    fi
    migrate data/telemetry.db db/telemetry
fi
