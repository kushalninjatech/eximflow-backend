#!/bin/bash
# Run a heavy (Docker/testcontainers) test command only when one of N machine-wide slots is free.
# Owner's limit: at most 3 Docker test runs at once on this Mac (it overheats).
# Usage: scripts/agents/docker-gate.sh <command...>     (GATE_SLOTS overrides N, default 3)
D=${EXIMFLOW_GATE_DIR:-/tmp/eximflow-docker-gate}; N=${GATE_SLOTS:-3}; mkdir -p "$D"
while true; do
  for i in $(seq 1 "$N"); do
    if mkdir "$D/slot$i.lock" 2>/dev/null; then
      echo "$$ $(pwd)" > "$D/slot$i.lock/owner"
      trap 'rm -rf "$D/slot'$i'.lock"' EXIT INT TERM
      "$@"; exit $?
    fi
    pid=$(cut -d' ' -f1 "$D/slot$i.lock/owner" 2>/dev/null)
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then rm -rf "$D/slot$i.lock"; fi
  done
  echo "docker-gate: all $N slots busy, waiting 30s" >&2; sleep 30
done
