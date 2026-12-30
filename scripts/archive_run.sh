#!/usr/bin/env bash
# Archive the current run. Usage (from anywhere): sudo bash scripts/archive_run.sh [model-name]
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -n "$(docker compose ps -q steward)" ] && [ -n "$(docker compose ps --status running -q steward)" ]; then
    echo "steward is running: run 'docker compose down' first" >&2; exit 1
fi
[ -f data/state/telemetry.jsonl ] || { echo "no run to archive" >&2; exit 1; }

# Default name: the model recorded in the last telemetry line that has one.
model=${1:-$(grep -o '"model": "[^"]*"' data/state/telemetry.jsonl | tail -1 | cut -d'"' -f4)}
base="data/archives/$(date +%F)-${model:-unknown-model}"
dest=$base; n=2
while [ -e "$dest" ]; do dest="$base-$n"; n=$((n + 1)); done
mkdir -p "$dest"

find data/state -mindepth 1 -maxdepth 1 ! -name '*.py' -exec mv -t "$dest" {} +
cp docker-compose.yml config/llama-swap.yaml "$dest"/
git rev-parse HEAD > "$dest/commit.txt" 2>/dev/null || true
echo "archived to $dest"