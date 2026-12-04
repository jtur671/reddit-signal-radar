#!/usr/bin/env bash
set -euo pipefail

repo=jtur671/reddit-signal-radar
workflow=fleet-monitor.yml
# A completed run still scanned the fleet even if its downstream Pages deploy failed.
# Never enqueue a second fleet job while an earlier one may still write its cursors.
runs=$(gh run list --repo "$repo" --workflow "$workflow" --branch main --limit 20 \
    --json createdAt,status)
recent=$(jq 'any(.[]; .status != "completed" or
    (.createdAt | fromdateiso8601) > now - 1800)' <<<"$runs")
if [[ "$recent" == true ]]; then
    echo "Fleet run active or started in the last 30 minutes"
    exit 0
fi
gh workflow run "$workflow" --repo "$repo" --ref main
