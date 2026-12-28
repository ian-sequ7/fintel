#!/bin/bash
# Start the live sidecar (127.0.0.1:8765) and the Astro dev server together.
# Ctrl-C stops both.
#
# Usage:
#   ./scripts/dev.sh
#   FINTEL_LIVE_PORT=8765 ASTRO_PORT=4321 ./scripts/dev.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_ROOT"

PY="${PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
export FINTEL_LIVE_PORT="${FINTEL_LIVE_PORT:-8765}"
ASTRO_PORT="${ASTRO_PORT:-4321}"

PIDS=()
cleanup() {
    trap - INT TERM EXIT
    for pid in "${PIDS[@]}"; do
        kill "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

PYTHONPATH="$PROJECT_ROOT" "$PY" cli.py live --port "$FINTEL_LIVE_PORT" &
PIDS+=($!)

# One server can't bind both families locally (--host localhost => [::1] only,
# --host 127.0.0.1 => IPv4 only; 0.0.0.0/:: would expose it to the LAN). Use 127.0.0.1.
(cd frontend && exec npx astro dev --port "$ASTRO_PORT" --host 127.0.0.1) &
PIDS+=($!)

# Announce the URL once Astro answers.
(
    for _ in $(seq 1 120); do
        if curl -s -o /dev/null -m 1 "http://127.0.0.1:$ASTRO_PORT/"; then
            echo "dev.sh: Open http://127.0.0.1:$ASTRO_PORT (http://localhost:$ASTRO_PORT also works where localhost resolves to IPv4)"
            exit 0
        fi
        sleep 1
    done
) &

# Exit as soon as either process dies, then cleanup stops the other.
while true; do
    for pid in "${PIDS[@]}"; do
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "dev.sh: process $pid exited, stopping the rest" >&2
            exit 1
        fi
    done
    sleep 1
done
