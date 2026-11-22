#!/usr/bin/env bash
# Show the timers, the latest pipeline runs and the latest digests. Run on the Pi.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== Timers"
systemctl list-timers 'defense-news-*' --no-pager
echo

echo "== Web sites"
for unit in defense-news-reader defense-news-admin; do
    printf '%-22s %s\n' "$unit" "$(systemctl is-active "$unit" 2>/dev/null || true)"
done
echo

echo "== Last 10 runs"
sqlite3 -header -column data/news.db "
    SELECT id, job, status, started_at, finished_at, substr(coalesce(error, ''), 1, 60) AS error
    FROM runs ORDER BY id DESC LIMIT 10;"
echo

echo "== Last 5 digests"
sqlite3 -header -column data/news.db "
    SELECT d.id, t.slug AS topic, d.status, d.created_at, d.sent_at, count(s.id) AS sent_to,
           substr(d.subject, 1, 60) AS subject
    FROM digests d JOIN topics t ON t.id = d.topic_id
    LEFT JOIN sends s ON s.digest_id = d.id AND s.status = 'sent'
    GROUP BY d.id ORDER BY d.id DESC LIMIT 5;"
echo

echo "== Articles by status"
sqlite3 -column data/news.db "SELECT status, count(*) FROM articles GROUP BY status;"
echo

echo "== Last 7 days per topic"
sqlite3 -header -column data/news.db "
    SELECT tp.slug AS topic, count(at.article_id) AS scored,
           sum(coalesce(at.override, at.status) IN ('selected', 'include')) AS selected,
           (SELECT count(*) FROM subscriptions sub JOIN recipients r ON r.id = sub.recipient_id
            WHERE sub.topic_id = tp.id AND r.active = 1) AS subscribers
    FROM topics tp
    LEFT JOIN article_topics at ON at.topic_id = tp.id
         AND at.scored_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-7 days')
    WHERE tp.active = 1 GROUP BY tp.id;"
echo
echo "Logs: journalctl -u defense-news-collect -u defense-news-weekly --since today"
