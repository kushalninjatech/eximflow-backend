#!/bin/bash
# Per-session cap on Docker test runs, on top of the machine-wide scripts/agents/docker-gate.sh.
# Usage (from a backend worktree): SESSION_GATE=s14 SESSION_SLOTS=2 scripts/agents/session-gate.sh <command...>
# Two orchestrators share one Mac: each caps its own builders (e.g. 2 slots) so the other keeps a slot.
L=${SESSION_GATE_DIR:-/tmp/eximflow-session-gate}/${SESSION_GATE:-default}; N=${SESSION_SLOTS:-2}
mkdir -p "$L"
while true; do
  for s in $(seq 1 "$N"); do
    if mkdir "$L/slot$s" 2>/dev/null; then
      echo $$ > "$L/slot$s/pid"
      trap 'rm -rf "$L/slot'$s'"' EXIT INT TERM
      "$(dirname "$0")/docker-gate.sh" "$@"; exit $?
    fi
    p=$(cat "$L/slot$s/pid" 2>/dev/null)
    if [ -n "$p" ] && ! kill -0 "$p" 2>/dev/null; then rm -rf "$L/slot$s"; fi
  done
  sleep 10
done
