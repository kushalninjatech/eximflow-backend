#!/bin/bash
# usage: train_finish.sh <branch>   (inside the worktree, after keep_both_merge.py)
# Commits the merge, formats, refreshes API_PLAN row statuses, runs lint/mypy/imports/heads/tests/scripts,
# then pushes. Stops (exit 1) before pushing if any check fails. (Totals and VERIFY.md are not
# committed since #797; CI publishes them on every push to dev.)
set -u
D=$(cd "$(dirname "$0")" && pwd)
python3 "$D/keep_both_merge.py" || exit 1
git add -A app tests docs alembic 2>/dev/null
git commit -q --no-edit || true
uv run ruff format -q app tests 2>&1 | grep -v VIRTUAL
make api-coverage >/dev/null 2>&1
if [ -n "$(git status --porcelain app tests docs)" ]; then
  git add -A app tests docs && git commit -q -m "chore: format and refresh API_PLAN statuses after merging dev

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
fi
uv run ruff check -q . 2>&1 | grep -v VIRTUAL && { echo "STOP: ruff"; exit 1; }
uv run ruff format --check -q . 2>&1 | grep -v VIRTUAL && { echo "STOP: format"; exit 1; }
uv run mypy 2>&1 | grep -v VIRTUAL | tail -1 | grep -q "^Success" || { echo "STOP: mypy"; uv run mypy 2>&1 | grep error | head -5; exit 1; }
uv run lint-imports 2>&1 | grep -q "0 broken" || { echo "STOP: imports"; exit 1; }
python3 scripts/ci/alembic_heads.py --check >/dev/null || { echo "STOP: heads"; python3 scripts/ci/alembic_heads.py --check; exit 1; }
for f in app/api/deps/__init__.py app/api/v1/router.py app/core/copy/__init__.py app/models/__init__.py app/core/numbering.py app/core/constants.py app/core/subjects.py app/services/timer_handlers.py app/services/compose/loader.py app/services/compose/context.py; do
  [ -f "$f" ] || continue
  new=$(comm -13 <(git show origin/dev:"$f" 2>/dev/null | grep -o '^# --- #[0-9]*.*' | sort | uniq -d) <(grep -o '^# --- #[0-9]*.*' "$f" | sort | uniq -d))
  [ -n "$new" ] && { echo "STOP: duplicated block in $f: $new"; exit 1; }
done
rows=$(grep '^| `[^|]*/' docs/product/API_PLAN.md | cut -d'|' -f2 | sort | uniq -d)
[ -n "$rows" ] && { echo "STOP: duplicated API_PLAN rows: $rows"; exit 1; }
t=$(uv run pytest -q -p no:cacheprovider tests/scripts 2>&1 | tail -1); echo "tests/scripts: $t"
case "$t" in *failed*|*error*) echo "STOP: tests/scripts"; exit 1;; esac
git push -q origin "$1" 2>&1 | grep -v '^remote:'; echo "pushed $1 $(git rev-parse --short HEAD)"
