#!/usr/bin/env bash
# Starts the scheduled pipeline run if this slot's run is missing. Called by heartbeat.yml
# (cron checks) and chain.yml (the timed chain). See heartbeat.yml for the rules.
set -euo pipefail
: "${GH_TOKEN:?}" "${REPO:?}"
TARGETS="${TARGETS:-23:15}"   # UTC; 6:15 pm New York in winter: after the close, so same-day earnings releases, closing prices and Keepa are in
MAX_ATTEMPTS="${MAX_ATTEMPTS:-3}"
RETRY_AFTER="${RETRY_AFTER:-7200}"   # seconds between attempts within one slot

now=$(date -u +%s); slot=0
for t in $TARGETS; do
  s=$(date -u -d "today $t" +%s)
  if [ "$s" -gt "$now" ]; then s=$(( s - 86400 )); fi
  if [ "$s" -gt "$slot" ]; then slot=$s; fi
done
since=$(date -u -d "@$slot" +%FT%TZ)
runs=$(gh api "repos/$REPO/actions/workflows/pipeline.yml/runs?branch=main&created=%3E%3D$since&per_page=50" \
         --jq '[.workflow_runs[] | select(.event == "schedule" or .actor.login == "github-actions[bot]")]')
active=$(jq '[.[] | select(.status != "completed")] | length' <<<"$runs")
ok=$(jq '[.[] | select(.conclusion == "success")] | length' <<<"$runs")
tries=$(jq 'length' <<<"$runs")
last=$(jq -r 'map(.created_at) | max // empty' <<<"$runs")
echo "slot $since: $tries scheduled run(s), $ok succeeded, $active still going, latest ${last:-none}"
if [ "$ok" -gt 0 ] || [ "$active" -gt 0 ]; then echo "this slot is covered"; exit 0; fi
if [ "$tries" -ge "$MAX_ATTEMPTS" ]; then echo "::warning::$tries attempts failed since $since; waiting for the next slot"; exit 0; fi
if [ -n "$last" ] && [ $(( now - $(date -u -d "$last" +%s) )) -lt "$RETRY_AFTER" ]; then echo "last attempt was under 2h ago"; exit 0; fi
gh api -X POST "repos/$REPO/actions/workflows/pipeline.yml/dispatches" -f ref=main
echo "dispatched pipeline.yml on main"
sleep 5   # let the new run register before a queued check looks
