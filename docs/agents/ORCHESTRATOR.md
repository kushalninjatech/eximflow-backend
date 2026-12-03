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

## 3b. Policies learned (batch 2, 2026-12-03)

- **CI is now a real full-suite gate** (#369): 12 test shards (by test file, `PYTEST_SHARD_*` in `tests/conftest.py`) + `static` + aggregate `check`; ~15 min wall-clock. Before #369, `check` timed out at 20 min on every PR (batch 1 merged without a full CI run; the local gate later confirmed dev green). CI also runs on pushes to `dev`/`stage` (#375). Repo is public: hosted runners are free, but the account runs ~20 jobs at once (one PR = 17 jobs).
- **Run waves through the workflow** `scripts/agents/batch-wave.workflow.js` (build fresh per ticket → independent checker → blind Opus review → one fix round → re-check). Pass tickets as `args.tickets` (`n, repo, wt, branch, model, review, risks, extra`). Resuming a stopped ticket = same script with `extra` "RESUMING: read the latest issue comment".
- **Migration tickets merge as a train**: stack the reviewed, unpushed branches (each = previous + own commits, migrations re-chained in order) with a fresh Opus "train builder" agent; open all PRs; let only the tail PR's CI run (cancel the others: the tail = dev + whole train); merge in order. Before each merge: `scripts/agents/train_step.sh <wt> <branch>` (merges dev in, resolves prefix-type append conflicts with `train_resolve.py`, regenerates API_PLAN/VERIFY, lint, single head, tests/scripts, pushes). Don't touch a branch another agent is stacking on: use a temp worktree and `git push origin HEAD:<branch>`.
- **Never force-push** (blocked). Rebase only branches that were never pushed; afterwards use GitHub update-branch or merge `dev` in.
- **Issues don't auto-close** (PRs merge into `dev`, not the default branch): close each ticket with a comment after merge.
- **New English keys need ar/fr/es** (locale parity tests): the frontend checker runs the whole `pnpm vitest run`, not only the ticket's paths.
- **Frontend e2e already fails on `main`** (`/payments/ageing` at 1024, overflow at 390 px, touch targets): pre-existing; merge on a green `check` until the follow-up fixes it.
- **Typed-client regeneration** needs label/mock updates when the backend adds enum values, and bumps the operation-count pin in `tests/unit/api/ops.test.ts`.
- **Pack tests follow the tier** (#374): new packs below Deep need only identity checks; `tests/packs/test_tax_id_check.py` tables and `docs/reference/verify_register.yaml` are append-only for pack tickets; `tests/packs/pack_baseline.py` is orchestrator-owned (raise `ROW_FLOOR` when a ticket deepens a row).
- **Agents stop well on wrong tickets** (6 stops this batch, all real): answer with an issue comment that amends ACs/Owns, then resume.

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

*As of 2026-12-03 10:10 IST (end of orchestrator session 2).*

- **Backend `dev`** = `62c638f` + later merges; Alembic head **0439**; `dev-contract` refreshed at 62c638f. Local full gate on `6937da7` (dev + #23): 18,148 passed, 2 xfailed (44 min).
- **Merged this session (backend):** #369 CI shards + gitleaks allowlist, #365 = #23, #371 = #53, #373 = #22, #374 pack tests follow tier, #372 = #26, #375 CI on dev push, train 1: #376 #57, #377 #38, #378 #78, #379 #109, #380 #181, #381 #42, #382 #239, #383 #302. All issues closed.
- **Merged (frontend):** #171 = #4, #172 typed-client sync after backend #23, #173 = #131.
- **Open, ready to merge (in this order):**
  1. **Train 2** (backend): #384 #25 → #385 #27 → #386 #49 → #387 #68 → #388 #79 → #389 #92 → #390 #19 → #391 #37. Tail #391 has dev merged in and its full CI is the gate (others' runs cancelled). When #391 is green: for each PR in order run `scripts/agents/train_step.sh eximflow-wt/t-<n> <branch>` then merge (MCP merge tool). Migrations: 0300 → 0439, 0301 → 0300.
  2. Backend **#392 = #24** (dev merged in; CI running). Merge when green.
  3. Frontend **#174 = #74** and **#175 = #6**: merge on green `check` (e2e fails pre-existing).
- **Built, needs a second blind review before PR:** #141 Arabic documents (branch `t/141-arabic-documents` @ 40ba7c8, local). First review scored correctness 5 with 2 blockers; the fix round fixed 9 items but switched fonts (Amiri, woff2) from the ticket's Noto TTF. Re-review, then PR.
- **Amended, ready to resume:** #55 (support requests: new `support.email` outbox kind, see issue comment). Worktree `eximflow-wt/t-55` (empty branch).
- **Ready next (batch 2 rest):** #31 port time zones (unblocked by #26), #128 destination requirements (unblocked by #38), E09 wave 0 (#196, #283, #297, #315, #318), E10 wave 0 (#185, #214, #253, #319, #323, #349), E11 wave 0 (#173, #255), frontend #44–#46, #61, #136. Most have migrations → next train.
- **Follow-ups to ticket:** FE: production bundle still ships mock code (AC2 split from #6; `scripts/check-prod-bundle.mjs` ready); FE e2e failures on main; FE `approvals/http.ts` doesn't send `reject reason_code`; backend `POST /outbox/{id}/report-wrong` missing from contract; es/fr/ar strings from the sync PR need translator review. BE: `invoice.imported` not in the Tally hook's EVENT_SOURCES (#24); flaky `tests/integration/compose/test_ai_assist.py::test_a_verbatim_quote_and_an_offered_variant_are_used` and `test_xlsx_bytes_do_not_depend_on_the_clock`; EU pack marks the XI VAT check VERIFIED while GB's identical check is UNOFFICIAL; demo seed sets every automation to `always_ask` until gate evidence exists (#23); #38 ADR 0301 §6 trade-off (gate drops `_global` EXPORT_DECL/IMPORT_DECL for merchant/transshipment) awaits owner confirmation; #26 roll-forward of calendar-day/month deadlines not implemented (ADR 0280 follow-up). Earlier: `test_exceptions_api.py` tie order; golden eval suites for gated automations; FE `demoted_reason` lacks `gate_reset`; report keys FE vs contract; `PLANNED_KINDS` drift; roles matrix lacks `screening:*`.
- **Owner decisions open:** `docs/product/DECISIONS.md` and #351; ADR 0250 decision 9 (only experts mark regulatory facts verified); ADR 0301 §6 (above). Note: `eximflow-backend` is a **public** repository.
