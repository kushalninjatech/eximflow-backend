#!/bin/bash
# usage: train_next.sh <issue#> <branch> <previous-train-branch>
# Merge-time step for a train branch after the previous one was squash-merged into dev:
# merge the previous branch's final state first (so the squash commit doesn't conflict with
# everything), then train_step.sh (merge dev, resolve append conflicts, regenerate, lint, single
# head, tests/scripts, push). Cancels the CI run the push starts: the train tail's run is the gate.
set -u
W=${EXIMFLOW_WT:-/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-wt}
STEP="$(cd "$(dirname "$0")" && pwd)/train_step.sh"
cd "$W/t-$1" || exit 2
git fetch -q origin
git merge --no-edit -q "origin/$3" >/dev/null 2>&1 || { echo "STOP: conflict merging $3: $(git diff --name-only --diff-filter=U)"; exit 1; }
"$STEP" "$W/t-$1" "$2" 2>&1 | grep -v VIRTUAL_ENV | tail -3
for id in $(gh run list --branch "$2" --limit 3 --json databaseId,status -q '.[]|select(.status!="completed")|.databaseId'); do
  gh run cancel "$id" >/dev/null 2>&1 && echo "cancelled CI $id"
done
