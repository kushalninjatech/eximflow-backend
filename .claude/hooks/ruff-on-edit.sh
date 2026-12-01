#!/usr/bin/env bash
# PostToolUse hook: format and auto-fix the Python file Claude just edited.
# Reads the hook payload on stdin; never blocks the edit.
set -u
file=$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("file_path",""))' 2>/dev/null)
case "$file" in
  *.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0
cd "$CLAUDE_PROJECT_DIR" || exit 0
uv run --quiet ruff format "$file" >/dev/null 2>&1
uv run --quiet ruff check --fix --quiet "$file" >&2 || true
exit 0
