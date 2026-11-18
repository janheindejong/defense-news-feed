#!/usr/bin/env bash
# Install or update the service on this machine (the Raspberry Pi).
# Run as your normal user from the project directory; it uses sudo where needed.
# Safe to re-run after every code update.
#
#   deploy/install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER="$(id -un)"
cd "$APP_DIR"

if [[ $EUID -eq 0 ]]; then
    echo "Run this as your normal user, not as root (it uses sudo itself)." >&2
    exit 1
fi

echo "==> Installing system packages"
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv sqlite3 >/dev/null

echo "==> Python environment"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
if ! .venv/bin/pip install -q -r requirements.lock; then
    echo "Exact versions from requirements.lock failed to install; falling back to requirements.txt" >&2
    .venv/bin/pip install -q -r requirements.txt
fi

echo "==> Configuration"
if [[ ! -f .env ]]; then
    echo "No .env found in $APP_DIR. Copy it from your PC (see deploy/README.md) and re-run." >&2
    exit 1
fi
chmod 600 .env

echo "==> Database"
mkdir -p data
db/migrate.sh
chmod +x deploy/*.sh

echo "==> systemd units"
for unit in deploy/systemd/*; do
    sed -e "s|@USER@|$APP_USER|g" -e "s|@DIR@|$APP_DIR|g" "$unit" \
        | sudo tee "/etc/systemd/system/$(basename "$unit")" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now defense-news-collect.timer defense-news-weekly.timer defense-news-backup.timer

echo "==> Web sites"
# Restart (not just start), so a code update takes effect.
sudo systemctl enable defense-news-reader.service defense-news-admin.service
sudo systemctl restart defense-news-reader.service defense-news-admin.service
if ! grep -q '^ADMIN_PASSWORD=.' .env || ! grep -q '^ADMIN_USER=.' .env; then
    echo "Note: set ADMIN_USER and ADMIN_PASSWORD in .env, then: sudo systemctl restart defense-news-admin" >&2
fi

echo
echo "Installed. Scheduled runs:"
systemctl list-timers 'defense-news-*' --no-pager
echo
HOST="$(hostname).local"
echo "Reader site:  http://$HOST:8000"
echo "Admin site:   http://$HOST:8010"
echo
echo "Run a collection now with:  sudo systemctl start defense-news-collect.service"
echo "Check on things with:       deploy/status.sh"
