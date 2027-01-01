#!/usr/bin/env bash
# Pack everything needed to diagnose a run. Usage: sudo bash scripts/diagnose.sh
# Read-only: it does not stop or change anything. Run it BEFORE 'docker compose down'.
set -uo pipefail
cd "$(dirname "$0")/.."

name="diagnostics-$(date +%Y%m%d-%H%M%S)"
tmp=$(mktemp -d); out="$tmp/$name"; mkdir -p "$out"
trap 'rm -rf "$tmp"' EXIT

# Run a command and keep its output, errors included; never stop the script.
grab() { local f="$1"; shift; { echo "\$ $*"; timeout 60 "$@"; echo "[exit $?]"; } > "$out/$f" 2>&1; }

grab containers.txt docker compose ps -a
ids=$(docker compose ps -q 2>/dev/null)
[ -n "$ids" ] && grab stats.txt docker stats --no-stream $ids
[ -n "$ids" ] && grab inspect.txt docker inspect -f '{{.Name}} status={{.State.Status}} restarts={{.RestartCount}} oom={{.State.OOMKilled}} mem_limit={{.HostConfig.Memory}}' $ids

# Logs, without the health-check noise.
docker compose logs --no-color --timestamps --tail 5000 2>&1 | grep -v '"GET / HTTP' > "$out/compose.log"

# Is the model server stuck?
llm() { grab "$1" docker compose exec -T ik-llama curl -s -m 10 "http://127.0.0.1:$2"; }
llm llm-running.txt 8080/running
llm llm-logs.txt 8080/logs
for port in $(grep -oE -- '--port [0-9]+' config/llama-swap.yaml | awk '{print $2}'); do
    llm "llm-health-$port.txt" "$port/health"
done

for f in telemetry.jsonl NARRATIVE.jsonl decisions.jsonl STATE.md STATE.log meta.json budget.json; do
    [ -f "data/state/$f" ] && cp "data/state/$f" "$out/"
done

cp docker-compose.yml config/llama-swap.yaml "$out/"
[ -f .env ] && grep -E '^WORLD_' .env > "$out/env-world.txt"   # only the WORLD_ settings
grab git.txt git -c safe.directory="$PWD" log --oneline -5
grab git-status.txt git -c safe.directory="$PWD" status --short
grab git-diff.txt git -c safe.directory="$PWD" diff --ignore-space-at-eol
grab host-memory.txt free -h
grab host-disk.txt df -h .
grab host-load.txt uptime
[ -f scripts/measure.py ] && [ -f "$out/telemetry.jsonl" ] && grab score.txt python3 scripts/measure.py "$out/telemetry.jsonl"

mkdir -p diagnostics
tar -czf "diagnostics/$name.tar.gz" -C "$tmp" "$name"
[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER" diagnostics
echo "Created diagnostics/$name.tar.gz"