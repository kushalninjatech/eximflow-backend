#!/bin/bash
# Run a ticket's verification gate on GitHub's Linux runners (Docker available) instead of this Mac (#664).
#
# Usage, from the ticket's worktree after committing:
#   scripts/agents/cloud-gate.sh <pytest args...>
#   e.g. scripts/agents/cloud-gate.sh tests/integration/lots tests/unit/test_lots.py -k "allocate or release"
#
# The gate (.github/workflows/agent-gate.yml, 4 pytest-xdist workers) runs: make lint, mypy, lint-imports,
# make api-coverage-check verify-report-check, pytest tests/scripts + the RLS and migration tests, then pytest <args>.
# Prints the run URL, then PASSED, or FAILED with the failed steps' log tail. Exit code = gate result.
#
# How: pushes HEAD plus one empty commit "gate: <args>" to gate/<branch>-<sha7>-<time>, watches the run, and
# deletes that branch afterwards. The ticket branch itself is neither changed nor pushed. Uncommitted changes
# are not tested, so the script refuses to run with any.
set -euo pipefail

if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "cloud-gate: commit your changes first (the gate tests the committed HEAD)" >&2
  exit 2
fi

args=""
if [ "$#" -gt 0 ]; then args=$(printf '%q ' "$@"); args=${args% }; fi
sha=$(git rev-parse HEAD)
slug=$(git rev-parse --abbrev-ref HEAD | tr '/' '-')
gate="gate/${slug}-${sha:0:7}-$(date +%s)"
commit=$(git commit-tree "HEAD^{tree}" -p HEAD -m "gate: ${args}")

# GitHub answers every new branch with a "create a pull request" hint on stderr: drop that, keep real errors.
git push -q origin "${commit}:refs/heads/${gate}" 2> >(grep -v '^remote:' >&2)
trap 'git push -q origin --delete "$gate" >/dev/null 2>&1 || true' EXIT

id=""
for _ in $(seq 1 36); do
  # By branch, not --workflow: gh resolves a workflow name only from the default branch (main).
  id=$(gh run list --branch "$gate" --limit 5 --json databaseId,workflowName \
    --jq '[.[] | select(.workflowName == "agent-gate")][0].databaseId // empty')
  [ -n "$id" ] && break
  sleep 5
done
if [ -z "$id" ]; then echo "cloud-gate: no run started for $gate" >&2; exit 3; fi

url=$(gh run view "$id" --json url --jq .url)
echo "cloud-gate: running ${url} (args: ${args:-none})"
# Poll one REST call every 90 s (gh run watch at 20 s drained the shared 5000/h quota, 2026-12-10).
concl=""
for _ in $(seq 1 80); do
  sleep 90
  st=$(gh run view "$id" --json status,conclusion --jq '"\(.status) \(.conclusion)"' 2>/dev/null || true)
  case "$st" in completed*) concl=${st#completed }; break;; esac
done
if [ "$concl" = "success" ]; then
  echo "cloud-gate: PASSED ${url}"
  exit 0
fi
gh run view "$id" --log-failed 2>/dev/null | tail -150 || true
echo "cloud-gate: FAILED ${url}"
exit 1
