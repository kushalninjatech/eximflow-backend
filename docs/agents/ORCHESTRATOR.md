# Orchestrator runbook (and current state)

For the lead Claude session that dispatches ticket agents, reviews, and merges. Read with `TICKET_STANDARD.md` (how tickets are written and verified) and `docs/AGENT_BRIEF.md` (what build agents follow). **Read `docs/agents/LESSONS.md` first** (problems already hit and solved; add an entry whenever you get stuck and solve something). The plan's entry point is the index issue **kushalninjatech/eximflow-backend#351**; the board is https://github.com/users/kushalninjatech/projects/1.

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

## 3c. Policies learned (orchestrator session 3, 2026-12-03)

- **Trains break on stale test premises, not just on code.** Train 2's tail failed on existing tests that hard-coded "a country without a pack" (BR, SG) or assumed every pack declares something. Fix such tests on `dev` first, in a test-only PR (#394: `tests/packs/no_pack.py::country_without_a_pack()` picks it from the registry). Never patch them on the tail.
- **A product bug found on the tail goes on the branch that introduced it**, then gets merged forward through the later train branches (#25's declaration fallback; #128's duplicate `FactStatus` enum). Before branches are pushed, rebase. After they are pushed, merge each branch into the next (`git merge <prev>` in each worktree, in order), push all, cancel every CI run except the tail's.
- **After a squash merge, merge the predecessor's final branch first.** The next train branch shares no history with the squash commit, so `train_step.sh` alone conflicts on everything. In the next worktree, run `git merge origin/<previous branch>` first, then `train_step.sh`. `scripts/agents/train_next.sh <n> <branch> <prev-branch>` does both.
- **Two classes with the same name break OpenAPI.** FastAPI then names both schemas by module (`app__core__..__FactStatus`), the public `FactStatus` schema disappears, and the frontend's typed client loses it. Reviewers: grep each new `class X(StrEnum)` name across `app/`.
- **The Docker gate drops `DYLD_*` variables** (macOS SIP strips them when they pass through `env`/scripts). WeasyPrint/pdfium tests then *skip* locally, and an agent's "passed" means less than it says. CI on Linux runs them. For PDF work, pass the variable through `--env-file` or run the PDF tests outside the gate (they are hermetic).
- **`gh pr checks` exits non-zero when any check fails.** A watcher must use `gh run view <id> --json status,conclusion`. After `gh run rerun`, wait until the status leaves `completed` before waiting for it to finish.
- **Waves stop on real ticket gaps (4 of 15 this session: #128, #196, #283, and #55 earlier).** Answer with an amendment comment: decide, widen *Owns* minimally, re-scope ACs, split out a new ticket if needed (#396). Then resume in the next wave with `extra: "RESUMING: read the LATEST issue comment"`.
- **Wave cost:** a 5-ticket Opus wave ≈ 2.5M subagent tokens and 45–90 min. A 4-ticket mixed wave ≈ 0.8M and 12 min.

## 3d. Policies learned (session s5, country packs, 2026-12-04/05)

Details, commands and the rest are in `docs/agents/LESSONS.md`.

- **Deep-pack waves stop on tests that pin a pack's exact contents.** Seen: the verified-only pack list, coverage EXPECTED rows, ROW_FLOOR, exact parameter, key, registration and retention sets, and "a pack with no schema" examples. Before dispatching a pack wave, grep that pack's tests for exact sets on the lists the wave extends, and fix them first in one test-only PR (#435, #447, #457 did this). Every pack dispatch `extra` says: never assert exact sets; if only coverage EXPECTED/ROW_FLOOR fail because the pack got deeper, finish and report the values.
- **The coverage row and ROW_FLOOR are orchestrator commits on the ticket branch.** Compute with `tests.packs.test_coverage.depths` and `scripts/agents/floor_auto.py`; floors only go up.
- **One ticket per country per wave; the next wave builds on the unmerged train tail** (`base` option), so a country's chain never waits for CI. Siblings for the same pack built in parallel (EU #197/#211/#218) cost manual merges (repeated keyword arguments, ADR sections). Prefer a chain for one pack.
- **Pack trains without migrations** still merge as trains (only the tail runs CI). Stack with `scripts/agents/stack_fix.py` and check for duplicate register ids after every keep-both.
- **Workflow:** `prebuilt` re-runs review on a stopped-but-built ticket; `approved` stops the checker failing on orchestrator commits.
- **Two orchestrators, one dev:** look for an open hotfix PR and message the other sessions before fixing dev (#435/#436 removed both copies of a duplicated block; #442 restored one).
- **A pack that can't state the law** with the core types gets a small core ticket, never a workaround (#166 → #444).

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

*As of 2026-12-03 13:45 IST (end of orchestrator session 3).*

- **Backend `dev`** = `130a4a2` (+ #395 if merged); Alembic head **0468**; `dev-contract` refreshed at 130a4a2. CI on `dev` pushes is the full gate (no local full gate this session).
- **Merged this session (backend):**
  - docs #393; #392 = #24.
  - **#394**: test-only fix for stale "country without a pack" premises.
  - **train 2**: #384 #25 (+ a fix so skeleton packs fall back to `_global` declaration types, `registry.declarations_of`), #385 #27, #386 #49, #387 #68, #388 #79, #389 #92, #390 #19, #391 #37.
  - **#403**: fixed the XLSX template byte-stability flake (openpyxl stamps `dcterms:modified` on save).
  - **train 3**: #397 #55, #398 #31, #399 #128 (+ a fix: one `FactStatus` enum), #400 #196, #401 #297, #402 #315.

  All of these issues are closed.
- **Merged (frontend):** #174 = #74, #175 = #6 (issues closed).
- **Open:** **#395 = #141 Arabic documents**. Dev (with train 3) is merged in; the conflict in `compose/context.py` was resolved by keeping both `lang/dir/font_faces` (#141) and `statements` (#128). CI is running: merge when green, close #141, refresh `dev-contract`. The frontend may need a typed-client regen for the `languages` field change.
- **Built, reviewed, re-checked, NOT pushed (train 4, next session's first job):**
  - #283 realisation requests (0464)
  - #318 claims register (0469)
  - #185 playbooks (0491)
  - #253 dashboards (0493)
  - #319 calls/meetings log (0499)

  Worktrees are `eximflow-wt/t-<n>` on `t/<n>-…`; the PR text is in `.scratch/PR.md`. All five were built on dev `91675e1`, with `down_revision` 0301. Train builder: rebase each onto the previous one (never pushed, so rebase is allowed) in the order 283 → 318 → 185 → 253 → 319. Re-chain 0464→0468, 0469→0464, 0491→0469, 0493→0491, 0499→0493. Then open PRs, let only the tail's CI run, and merge with `scripts/agents/train_next.sh`.
- **Ready next:**
  - **#396** outgoing payments settle supplier bills (new this session; risk:high, opus; #196 is merged, so it is unblocked).
  - E10 wave 0 rest: #214 share links, #323 accounting sync framework, #349 import LC (all risk:high, opus).
  - E11 wave 0: #173 outside people (risk:high), #255 sales agents.
  - Frontend #44–#46, #61, #136.
- **Orchestrator decisions taken this session (the owner may revisit; each is in the issue comments):**
  - #141: Amiri font instead of Noto Naskh Arabic; a language guard (Arabic only for CI/PI/PL when explicitly asked for).
  - #128: `ready_to_ship` → the `docs` stage; derived requirement codes `REF_/REG_/STMT_`; manual moves get 409, derived moves are held back.
  - #196: settlement split out to #396.
  - #283: option A. Write-offs and reductions become internal credit notes on the invoices; timer re-arm was dropped until E06 deadline alerts.
- **Follow-ups to ticket:**
  - **New this session:**
    - Arabic PDF bytes are not deterministic on Linux CI (the test was dropped from #141), so regenerating an Arabic document always creates a new version.
    - #55: with `MAILER_PROVIDER=none` the support email item fails visibly as `no_handler`.
    - #31: a stored zone that came from the country fallback reads `exact=True` (there is no provenance column).
    - #283: an approved extension blocks undoing that record's payment allocation; a payment matched after an extension gets the pack's deadline, not the extended one; India's `above_pack_limit` compares invoice totals.
    - #318: received-claim audit withholds amounts; reopening keeps `rejection_reason`.
    - #253: team widgets on personal saved views need a rule.
    - #128: `fact_status` reads `to_verify` on every legacy document rule.
    - #128/#141: other services still count non-document requirement rows (#128's review: `shipment_summary_service`, `operations_service`; partly fixed).
  - **Carried over:**
    - FE: the production bundle still ships mock code (`scripts/check-prod-bundle.mjs`); FE e2e failures on main; FE `approvals/http.ts` doesn't send the reject `reason_code`; es/fr/ar strings from the sync PR need translator review; FE `demoted_reason` lacks `gate_reset`; report keys differ between FE and the contract.
    - BE:
      - `POST /outbox/{id}/report-wrong` is missing from the contract.
      - `invoice.imported` is not in the Tally hook's EVENT_SOURCES.
      - Flaky `test_ai_assist.py::test_a_verbatim_quote_and_an_offered_variant_are_used`.
      - The EU XI VAT check is VERIFIED while GB's is UNOFFICIAL.
      - The demo seed sets `always_ask` for every automation.
      - ADR 0301 §6 and ADR 0280 roll-forward.
      - `test_exceptions_api.py` tie order.
      - Golden eval suites.
      - `PLANNED_KINDS` drift.
      - The roles matrix lacks `screening:*`.
- **Owner decisions open:** `docs/product/DECISIONS.md` and #351; ADR 0250 decision 9; ADR 0301 §6; the decisions listed above. Note: `eximflow-backend` is a **public** repository.
