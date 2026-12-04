#!/bin/bash
# usage: train_step.sh <worktree> <branch>
set -u; cd "$1" || exit 2
git fetch -q origin
if ! git merge --no-edit origin/dev >/dev/null 2>&1; then
  files=$(git diff --name-only --diff-filter=U)
  echo "conflicts: $files"
  python3 "$(dirname "$0")/train_resolve.py" $files || { echo "STOP: manual resolution needed"; exit 1; }
  git add $files && git commit -q --no-edit || exit 1
fi
make api-coverage verify-report >/dev/null 2>&1; if [ -n "$(git status --porcelain docs)" ]; then git add docs && git commit -q -m "chore: regenerate API_PLAN/VERIFY after merging dev" ; fi
uv run ruff check -q . 2>/dev/null && uv run ruff format --check -q . 2>/dev/null || { echo "STOP: lint"; exit 1; }
heads=$(uv run alembic heads 2>/dev/null | wc -l | tr -d ' '); [ "$heads" = 1 ] || { echo "STOP: heads=$heads"; exit 1; }
uv run mypy >/dev/null 2>&1 || { echo "STOP: mypy (a merge may have kept an append-only block twice)"; exit 1; }
uv run pytest -q -p no:cacheprovider tests/scripts 2>&1 | tail -1
git push -q origin "$2" && echo "pushed $2"
