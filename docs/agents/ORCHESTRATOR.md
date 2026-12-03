# Orchestrator runbook (and current state)

For the lead Claude session that dispatches ticket agents, reviews, and merges. Read with `TICKET_STANDARD.md` (how tickets are written and verified) and `docs/AGENT_BRIEF.md` (what build agents follow). The plan's entry point is the index issue **kushalninjatech/eximflow-backend#351**; the board is https://github.com/users/kushalninjatech/projects/1.

## 1. Paths

| What | Where |
|---|---|
| Backend main checkout (on `main`) | `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-backend` |
| Frontend main checkout | `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-frontend` |
| Ticket worktrees | backend `eximflow-wt/t-<issue#>`, frontend `eximflow-frontend-wt/t-<issue#>`, branch `t/<issue#>-<slug>` from `origin/dev` |
| Backend contract for the frontend | `eximflow-wt/dev-contract` (detached at `origin/dev`); refresh after every backend merge: `git -C eximflow-wt/dev-contract fetch -q origin && git -C eximflow-wt/dev-contract checkout -q --detach origin/dev && (cd eximflow-wt/dev-contract && make openapi)` |
| Docker gate (max 3 heavy test runs at once) | `scripts/agents/docker-gate.sh <command>` (in any backend worktree) |

GitHub: owner `kushalninjatech` (gh CLI logged in as kushalninjatech; push over SSH). Orchestrator may merge PRs (`mcp__github__merge_pull_request` is allowed). Build agents never push or merge; they commit, the orchestrator pushes and opens the PR.

## 2. The loop (per ticket)

1. **Pick** from `label:status:agent-ready -label:status:blocked`, highest priority first (see §6). Check *Owns* doesn't overlap a ticket in progress.
2. **Prepare:** `git -C <repo> worktree add -q -b t/<n>-<slug> <wt path> origin/dev`; `gh issue edit <n> --add-label status:in-progress --remove-label status:agent-ready`.
3. **Dispatch** a fresh agent (not a fork) with the template in §4. Model: Sonnet unless the ticket has `model:opus` or `risk:high`.
4. **On report:** rerun yourself in the worktree: `make lint`, `uv run mypy`, `uv run lint-imports`, `uv run pytest -q -p no:cacheprovider tests/scripts <the ticket's hermetic tests>`, and the ticket's Docker tests through the gate. Frontend: `pnpm typecheck && pnpm lint && pnpm check:wording && pnpm vitest run <paths>`.
5. **Review:** blind Opus review (template §5) for every `M`, every `risk:high`, and every Sonnet-built ticket except small mechanical ones; docs-only: orchestrator mechanical checks (paths exist, fields covered, `tests/scripts`).
6. **Fix round:** `SendMessage` to the *same* agent with the numbered defects (it keeps its context). Repeat 4–5 only for what changed.
7. **Merge:** `git fetch && git rebase origin/dev` in the worktree; resolve adjacent-append conflicts by keeping both blocks; re-chain migrations if two heads (`down_revision` = current head); add an `API_PLAN.md` row for any new route with `x-screens` (else `tests/scripts/test_api_coverage.py` fails); push; open PR (body: what changed, AC evidence, review outcome, verification); **merge when GitHub CI is green** (CI runs the full suite: lint, types, boundaries, unit + integration via testcontainers); then refresh `dev-contract` if the API changed.
8. **Unblock:** relabel tickets whose blockers merged (`status:blocked` → `status:agent-ready`) with a comment.

Per batch (or daily): one full gate on `dev` through the docker gate (`EXIMFLOW_REQUIRE_DOCKER=1 make check`, ~50 min) unless CI already covers it.

## 3. Policies learned (batch 1, 2026-12-03)

- Blind review caught real bugs in 6 of 8 tickets, for **both** models (a safety hole in #23, a "false Deep" in #21, a test that tested nothing in #18). Keep it for M/risk tickets.
- Sonnet passed first time on a small ticket once the brief's "Lessons from review" existed; feed every recurring review finding into `docs/AGENT_BRIEF.md`.
- Agents stop correctly when a ticket is wrong (#23): amend the ticket in a comment (scope, which tests may change and how), then resume the same agent.
- Orchestrator misses so far: not running all of `tests/scripts` and `make lint` on review (both now standard).
- Frontend types must be regenerated from the fresh `dev-contract` right before merging a frontend PR (the backend moves underneath).

## 4. Dispatch prompt template (build agent)

```
You are a senior <backend|frontend> engineer on EximFlow. Implement GitHub issue kushalninjatech/<repo>#<n> exactly as written.
1. Read the ticket and its comments: `gh issue view <n> -R kushalninjatech/<repo> --comments`.
2. Read docs/AGENT_BRIEF.md (incl. "Lessons from review"), CLAUDE.md and docs/agents/TICKET_STANDARD.md in your worktree. The ticket wins where they differ.
3. Worktree: <path>, already on branch <branch> from dev. Work only there. Run `uv sync` / `pnpm install --frozen-lockfile --prefer-offline` first.
4. Migrations: keep the reserved revision id; down_revision = current head (`uv run alembic heads`).
5. Run Docker/integration pytest only through `scripts/agents/docker-gate.sh <command>`; never the full suite (CI runs it). Always run `make lint` and `uv run pytest -q -p no:cacheprovider tests/scripts`.
6. Commit on your branch (message ends with the Co-Authored-By line). Do not push, merge or rebase.
7. Final message = the PR description (.github/pull_request_template.md) with branch, final sha, and the tail of every verification command. If you stop on a stop condition, put the issue comment text in your final message.
Keep going until every AC is proven by a passing test you ran.
```

## 5. Review prompt template (blind, Opus)

```
You are a senior reviewer. Review one implementation of kushalninjatech/<repo>#<n>. Read the ticket and comments (`gh issue view ...`). Standard: TICKET_STANDARD §8 and AGENT_BRIEF "Lessons from review".
Code: worktree <path>; diff `git -C <path> diff origin/dev...HEAD`. Static checks/tests already pass. Read-only; hermetic tests allowed.
Look for real defects: <ticket-specific risks>. Output (< 450 words): scores 1–5 (correctness, tests, scope, conventions), defects with file:line and severity (blocker/should-fix/nit), verdict.
```

## 6. Token economy (pipeline v2; research in `research/token-efficiency.md`)

Cost ≈ turns × context re-read per turn. In order of payoff:
1. **Restart the orchestrator session** when its context gets long (rule of thumb: after ~15–20 merged tickets, or once a session has run ~4–6 hours, or when replies slow down). Before restarting, update §7 below and the index issue.
2. Sonnet by default; Opus only for `model:opus`/`risk:high` and reviews; Haiku for mechanical work (translations, counts, renames).
3. Build agents start fresh (never fork the orchestrator: forks inherit its whole context).
4. Reviews get the ticket + diff only, capped turns; Sonnet first pass for small tickets.
5. CI is the full-suite gate; agents run only affected tests locally.
6. Batch a country's pack chain (identity → customs → money → acceptance) in one agent session.
7. Trials pending owner OK: Ponytail plugin (minimal-code), LSP/Serena code navigation, output-trimming hook. A/B on ~10 tickets each before adopting.

## 7. Current state (update before every restart)

*As of 2026-12-03 07:40 IST.*

- **Baseline:** backend and frontend `main` = T0 baseline; `dev` ahead with batch 1. `stage` not yet promoted.
- **Merged to backend `dev`:** #236 (PR #353), #20 (#355), #17 (#356), #170 (#357), #21 (#360), #18 (#361), #155 (#363); orchestrator fixes #1, #352, #354, #358, #359, #362, #364.
- **Merged to frontend `dev`:** #8 (PR #170), harness docs (#2, #5, #164).
- **CI is broken for every PR (pre-existing; fix FIRST, as its own small PR):**
  1. The `check` job has `timeout-minutes: 20` in `.github/workflows/ci.yml` but the full suite takes ~35 min, so it is cancelled every run ("The operation was canceled"). Raise it (e.g. 60) or shard the tests (pytest-xdist / split unit vs integration jobs).
  2. The `secrets` job (gitleaks v8.30.0, `git` mode, `--redact`, `.gitleaks.toml`) reports "leaks found: 6" on every PR (also docs-only PRs #366–#368), while the same scan locally on `dev` and on the #23 branch finds 0. Likely a checkout/history difference (fetch-depth, PR merge ref) — reproduce with the workflow's exact checkout, list RuleID/File/Commit (values redacted), then fix: rotate anything real (the repo is PUBLIC), or allowlist synthetic test fixtures in `.gitleaks.toml` with a reason.
  Until CI is fixed, merge only on the orchestrator's local evidence (as batch 1 did).
- **Open:** backend **PR #365 = #23 autonomy gates** — reviewed, fixes done, fast checks green; its CI failed only for the two pre-existing CI problems above (check timed out at 20 min; gitleaks). Agent + orchestrator local evidence is green (fast checks 1750 passed; Docker suites 614+40 passed). Merge after the CI fix PR is green, or on local evidence if the owner agrees.
- **Full gate on dev (07:35):** 18,054 passed, 2 xfailed (#155 step 10c, intended), 1 failed — the timer-kind inventory test missing `fx_contract.maturity` (#236); fixed by PR #367. Rerun after #23 merges.
- **Ready next:** frontend #4 (sidebar counts; both blockers merged). New frontend tickets #165–#169 own the `UNTRACKED` entries in `PENDING_MOCKS`.
- **Batch 2 plan:** E06 wave 0 (#26, #31, #53, #57, #78, #109, #128, #141), pack skeletons #25 and #38 (E07-APAC #298), new-pack skeletons #27 GB, #49 BR, #68 CH, #79 TR, #92 SA, E02 backend wave 1 (#19, #24, #37, #42, #55), E03 wave 0 (#22, frontend #6), E08 #239/#302, E09/E10/E11 wave 0, E13 #181, E14 #74/#131, frontend #4.
- **Owner decisions open:** `docs/product/DECISIONS.md` (51 rows) and the table in #351. Owner asked to confirm ADR 0250 decision 9 (only experts mark regulatory facts verified).
- **Follow-ups noticed:** `test_exceptions_api.py` relies on row tie order (add `id` tiebreak); golden eval suites missing for gated automations (no gate can be met in production); frontend `demoted_reason` lacks `gate_reset`; report keys differ FE vs contract; `PLANNED_KINDS` drift; roles matrix lacks `screening:*`.
