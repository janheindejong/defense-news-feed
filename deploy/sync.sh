#!/usr/bin/env bash
# Copy the code from this machine to the Pi. Run on your PC.
#
#   deploy/sync.sh pi@raspberrypi.local            # to ~/defense-news
#   deploy/sync.sh pi@raspberrypi.local /srv/news  # to another directory
#
# Never copies or deletes the Pi's database, virtualenv or .env.
# Afterwards, run deploy/install.sh on the Pi to apply the update.
set -euo pipefail

HOST="${1:?usage: deploy/sync.sh user@host [remote-dir]}"
REMOTE_DIR="${2:-defense-news}"

cd "$(dirname "$0")/.."
rsync -av --delete \
    --exclude '.venv/' \
    --exclude 'data/' \
    --exclude '.env' \
    --exclude '__pycache__/' \
    --exclude '*.pyc' \
    ./ "$HOST:$REMOTE_DIR/"

echo
echo "Synced. To apply: ssh $HOST 'cd $REMOTE_DIR && deploy/install.sh'"
