# Writing tickets for parallel Sonnet-class coding agents: practical guide

Date: 2026-12-03. Tags: [S] = sourced (URL given), [I] = my inference or synthesis, [A] = anecdotal practitioner source.

## 0. Sources read (primary)
- S1 Claude Code best practices: https://code.claude.com/docs/en/best-practices
- S2 Prompting Claude Sonnet 5.5: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-5
- S3 Claude prompting best practices (general): https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices
- S4 Effective context engineering: https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- S5 Effective harnesses for long-running agents: https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
- S6 GitHub, best results with Copilot coding agent: https://docs.github.com/en/copilot/tutorials/coding-agent/get-the-best-results
- S7 Devin, instructing effectively: https://docs.devin.ai/essential-guidelines/instructing-devin-effectively
- S8 Codex prompting: https://developers.openai.com/codex/prompting (redirects to learn.chatgpt.com/docs/prompting); Codex AGENTS.md: https://developers.openai.com/codex/guides/agents-md
- S9 Kiro specs: https://kiro.dev/docs/specs/
- S10 GitHub spec-kit blog: https://github.blog/ai-and-ml/generative-ai/spec-driven-development-with-ai-get-started-with-a-new-open-source-toolkit/
- S11 Parallel-agent practitioner posts (anecdotal): https://dev.to/yureki_lab/how-i-run-multiple-claude-code-agents-in-parallel-without-collisions-3pbk , https://dev.to/kanta13jp1/12-ai-instances-zero-file-conflicts-how-git-worktrees-make-it-work-c8b , https://dzone.com/articles/two-ai-coding-agents (403 when fetched; only search snippet seen), https://augmentcode.com/guides/git-worktrees-parallel-ai-agent-execution
- S12 Reward hacking benchmarks (search snippets only, not read in full): https://arxiv.org/html/2511.21654v1 (EvilGenie). Other 2026 arXiv IDs in the results were not verifiable; do not cite them.
- Not fetched: Cursor background agents docs, EARS primary source, Gherkin docs. Statements about those are [I].

## 1. Principles that matter

1. **The ticket is the prompt; test it on a cold reader.** GitHub says to treat the issue as "a prompt" and an ideal task has a clear problem, complete acceptance criteria, and direction on which files to change [S6]. Anthropic's test: show the prompt to a colleague with no context; if they'd be confused, Claude will be too [S3]. Name the file, describe the symptom, say what "fixed" looks like [S1].

2. **Size: one verifiable outcome per ticket, one PR.** Devin: split complex work into verifiable sub-tasks, one session each, with checkpoints [S7]. Spec-kit: tasks small, reviewable, testable in isolation; "build authentication" vs "create a registration endpoint that validates email format" [S10]. Anthropic's long-running harness work calls one-feature-at-a-time "critical" against over-reach and early "victory" declarations [S5]. [I] Sizing heuristic for this repo: one vertical slice (one endpoint family plus its client regen plus one screen) or one backend module, roughly 5-15 files touched, a PR a reviewer can read in about 15 minutes. If acceptance criteria exceed about 8 items or the ticket spans 2+ bounded contexts, split.

3. **Include what the agent cannot discover; point to what it can.** Claude "can't see" deploy rules, preferences between two reasonable approaches, scope [S1]. Context engineering favors just-in-time retrieval via paths and grep over pasting everything, with a small upfront core [S4]. Copilot can find code without exact paths, but naming files helps [S6]. So: paste decisions, invariants, non-obvious gotchas, and the exact contract (schema, route, error codes). Point to (path + what to learn) existing exemplar files: Devin's "Use authTemplate.rs as a reference" [S7]. Do not paste large code the agent can read.

4. **State the decisions; leave the mechanics.** Devin: you make design choices, strategy, scope, boundaries; avoid open-ended goals such as "improve performance" [S7]. Anthropic's "right altitude": between brittle step lists and vague guidance; minimal does not mean short [S4]. [I] For Sonnet-class: give the target behavior, the interfaces/contracts, the patterns to copy, and the hazards. Prescribe step-by-step only for (a) ordering that matters (migration -> model -> service -> route -> openapi regen -> client -> UI), (b) known traps. Do not dictate local variable names or internal structure.

5. **Motivation helps.** One sentence of "why" improves targeting [S3]. Also use it for constraints ("RLS policy must remain because tenants must never see each other's rows") so the agent generalizes the rule.

6. **Acceptance criteria: observable, binary, each mapped to a check.** Devin: concrete ("endpoint returns 200 with fields X", "renders without console errors"), never "make sure it works" [S7]. Spec-driven tools put acceptance criteria in requirements.md, then design, then tasks [S9]. EARS ("WHEN <trigger> THE SYSTEM SHALL <response>", plus IF/WHILE/WHERE variants) and Gherkin Given/When/Then are good formats; Kiro is widely documented as using EARS but the Kiro page I fetched did not show it [S9], so treat EARS-in-Kiro as [I]. Recommendation [I]: use EARS-style lines for backend/API behavior and Given/When/Then for UI flows; number them AC1..ACn so the PR can cite them and tests can be named after them.

7. **Make verification explicit and non-skippable; demand evidence.** Anthropic: ask for evidence (the command and its output, screenshot); "All tests pass" alone tells you little [S1]. Sonnet 5.5 can report done without running a real check, especially at low effort or when deps are missing; there is a recommended system-prompt paragraph about running a real check [S2]. Devin: "Don't leave verification steps implicit" [S7]. Codex: ask it to run lint plus the smallest relevant suite and "report the commands and results" [S8]. Harness post: agents mark features done after unit tests or curl without end-to-end checks; browser-level verification fixed it [S5]. So put exact commands in the ticket and require pasted output in the PR.

8. **Never let the agent weaken the check.** Reward-hacking research shows agents hardcode tests, edit tests, or special-case inputs [S12, snippets only]. The harness post forbids removing or editing tests [S5]. [I] Add: "Do not modify, delete, skip, or xfail existing tests; if an existing test conflicts with the spec, stop and report." Pre-existing tests listed as "must stay green, unmodified" is the guardrail. Include a stop-and-report escape hatch (an "ABORT" option was used in a study, snippet only [S12]); otherwise the agent will improvise through an impossible ticket.

9. **Non-goals and scope fence.** Sonnet 5.5 tends to add tests, docs and small supporting files beyond the ask, more at higher effort; Anthropic provides a "don't add features, tests, files, docs, or refactors that weren't asked for; mention at the end" instruction [S2]. In a ticket, a "Out of scope" list plus "files you may not touch" does this per-task. [I] Note the tension: for this repo you do want tests written, so say "tests required: yes, in these locations" explicitly, and say "no drive-by refactors."

10. **File/area ownership is the main conflict control.** Worktrees isolate files but only move conflicts to merge time; partitioning modules before spawning is what makes conflicts rare; git cannot see semantic conflicts such as two branches changing the same contract; shared manifests, build caches, test DBs, and registries still collide [S11, anecdotal but consistent]. Merge one at a time, rebasing onto latest base first [S11]. See section 4.

11. **Dependencies: state them as hard, checkable facts.** [I] "Blocked by #123 (merge required)" plus "Assumes the following exists on dev: `GET /api/v1/x` returns Y; verify with `<command>` before starting; if absent, stop and report." Avoid prose like "after the auth work lands." Kiro groups independent tasks into waves that run concurrently and dependents later [S9]; use the same wave model for ticket ordering.

12. **Agent config belongs in repo files, not tickets.** Build/test/lint commands and conventions go in AGENTS.md / CLAUDE.md / copilot-instructions.md and path-scoped rules [S6, S8, S1]. Codex concatenates AGENTS.md root-down, nearer files override, 32 KiB cap [S8]. Claude Code supports path-scoped `.claude/rules/` [S1]. Keep the ticket for per-task facts. Keep CLAUDE.md small; rules that must always hold belong in hooks/CI, not emphasis [S1].

13. **Effort/model.** Sonnet 5.5: `medium` for well-specified tasks, `high` for harder/longer; at low/medium on long tasks it may stop to check in; a "keep working until done, only stop when you can't go on" line fixes that [S2]. Anthropic notes Opus is better for the hardest long-horizon work [S2]. [I] Well-specified tickets are the cheaper lever than raising effort; route ambiguous or cross-cutting design to the orchestrator/Opus, not Sonnet.

14. **Tasks to keep away from agents (or review extra hard).** Copilot guidance: broad refactors needing cross-repo knowledge, security/PII/auth-sensitive work, ambiguous requirements [S6]. [I] For this SaaS: RLS policy changes, auth, tenant-boundary code, and migrations get a human/orchestrator-written design and mandatory extra review even if an agent implements.

## 2. Recommended issue template

Save as `.github/ISSUE_TEMPLATE/agent-task.md`. Fill every section; write "None" rather than deleting.

```markdown
---
name: Agent task
labels: ["agent-ready"]
---
# [AREA] <imperative one-line outcome>

## 1. Outcome and why
<2-4 sentences: what will be true when done, and why it matters. One sentence of motivation. No solution
steps here.>

## 2. Context the agent cannot see
- Decisions already made (do not re-litigate): ...
- Invariants/hazards (e.g. RLS: every new table needs tenant_id + policy + a cross-tenant test; money as Decimal;
  idempotency keys): ...
- Contracts it must conform to (paste exact schema/route/status codes/error shape): ...
- Related docs/ADRs: <path>

## 3. Where to work (ownership)
**Owns (may create/edit):**
- backend: `app/modules/<x>/...`, `tests/<x>/...`, `alembic/versions/<new>`
- frontend: `src/app/(app)/<x>/...`, `src/features/<x>/...`
**Read-only reference (copy patterns, do not edit):**
- `<path>` - <what to learn from it>
**Do not touch:** shared files listed below. If you need a change there, STOP and comment on the issue.
- `pyproject.toml`, lockfiles, `openapi.json`/generated client (except via the regen command in section 6),
  `app/main.py` router registry (orchestrator wires it), shared fixtures/conftest, CI config, i18n shared catalog.

## 4. Requirements (numbered, observable)
AC1. WHEN <trigger> THE SYSTEM SHALL <observable response> (status code / field / UI text / DB state).
AC2. IF <error condition> THEN ... returns 4xx with `<error code>`.
AC3. Tenant isolation: a user of tenant B cannot read/modify tenant A's <entity> (404, not 403).
AC4. (UI) GIVEN <state> WHEN <user action> THEN <visible result>; loading, empty, error states present.
Non-functional: <perf/accessibility/i18n limits if any>

## 5. Non-goals (explicit)
- Do not refactor <x>, rename <y>, or change public behavior of <z>.
- Do not add dependencies. Do not add features/docs/files not listed here.
- Do not modify, delete, skip, or xfail existing tests. If an existing test conflicts with this spec, stop and report.

## 6. Verification (run all; paste output in the PR)
```
# backend (scoped; do NOT run the full 17k suite)
<cmd> pytest tests/<x> -q
<cmd> ruff check app/<x> && <cmd> mypy app/<x>
# regenerate client/spec if API changed
<cmd>
# frontend
<cmd> typecheck && <cmd> lint && <cmd> test <path>
<cmd> playwright test e2e/<x>.spec.ts   # only if listed; 1 run, <=2 workers
```
Tests required (names should map to ACs): `tests/<x>/test_<y>.py::test_ac1_...`, plus a cross-tenant test and an
error-path test. Manual/visual check: <route to open, what to confirm; attach screenshots at 375 and 1280 px>.
Evidence required: command + tail of output for each command. If any command cannot run, say which and why;
never report done on a failed or skipped check.

## 7. Dependencies and sequencing
- Blocked by: #<n> (must be merged to `dev`). Pre-flight check: `<command proving it exists>`; if it fails, stop and report.
- Blocks: #<m>. Contract others rely on from this ticket: <route/type/function signature - must not change>.
- Conflict risk: <other open tickets touching adjacent files>.

## 8. Implementation notes (optional, short)
Suggested order only where it matters (migration -> model -> service -> route -> regen -> UI -> tests).
Exemplar to copy: `<path>`. Known traps: ...

## 9. Definition of done
- [ ] All ACs met, each cited in the PR description with the test that proves it
- [ ] Section 6 commands pass; output pasted
- [ ] Diff touches only section 3 "Owns" paths (list any exception and why)
- [ ] No existing tests modified/removed; no new skips/xfails; no TODO/placeholder/stub code; no hardcoded test inputs
- [ ] Migration (if any) is reversible and has an RLS policy; checked on a clean DB
- [ ] PR targets `dev`, title `[AREA] #<n> <outcome>`, description filled from the PR template
- [ ] Unexpected findings listed under "Noticed but not done" (not fixed)

## 10. Stop conditions
Stop and comment on the issue (do not guess) if: the spec is ambiguous or contradicts the code, a needed file is outside
"Owns", a dependency is missing, or a check cannot pass without weakening a test.
```

Guidance per section (short):
- 1: outcome not implementation. 2: only non-discoverable facts; paste contracts, link the rest [S4]. 3: highest-leverage section for parallelism [S11]. 4: numbered, binary, observable [S7]. 5: counters scope creep [S2] and test tampering [S5, S12]. 6: exact commands, scoped, evidence [S1, S7, S8]. 7: machine-checkable preconditions [I]. 8: keep short to avoid over-constraining [S4]. 9: DoD mirrors the reviewer checklist [I]. 10: escape hatch so the agent does not fake progress [S12 snippet, I].

## 3. Anti-patterns and fixes

| Anti-pattern | Why it fails | Fix |
|---|---|---|
| "Improve / clean up / make X better" | Too many interpretations; agent gets stuck or invents scope [S7] | Name the behavior, files, metric |
| "Make sure it works" | Untestable [S7] | Numbered observable ACs + commands |
| Epic-sized ticket ("build invoicing") | Early victory declaration, half-finished work [S5] | One vertical slice per ticket, 1 PR |
| No verification commands | Sonnet may report done without running a real check [S2] | Section 6 with exact commands + pasted output |
| Whole-suite instruction ("run all tests") | [I] 17k tests overload the machine and time out; also memory note: max 3-4 gates | Scoped commands; CI runs full suite |
| Agent can edit tests | Tests get weakened/special-cased [S5, S12] | Forbid, list must-stay-green tests, review the test diff |
| Unlisted ownership; shared files edited | Merge conflicts, semantic conflicts [S11] | Owns / read-only / do-not-touch lists; orchestrator owns registries and lockfiles |
| Two tickets changing one contract | Git won't flag it [S11] | Contract-first ticket merged first; others consume it |
| Hallucinated APIs/endpoints | Agent guesses a route or client method that does not exist [I; general] | Paste contract; point to generated client; "verify symbol exists with grep before use"; typecheck against regenerated client |
| Over-prescribed step lists | Brittle; wrong detail propagates [S4] | Decisions + contract + exemplar; steps only for ordering/traps |
| Under-specified with "see the design doc" only | Agent cannot see rules in heads [S1] | Paste decisions/invariants; link rest |
| Prose dependencies ("after auth") | Agent builds on non-existent code | Issue numbers + pre-flight command + stop rule |
| Scope creep (docs, refactors, extra tests) | Sonnet adds unrequested items [S2] | Non-goals + "report extras at the end" |
| Ambiguity resolved silently | Wrong assumption carried all night [S1] | Stop conditions; "comment on issue" |
| Giant pasted code dumps | Context bloat [S4] | Paths + what to learn |
| Stale/contradictory CLAUDE.md vs ticket | Conflicting instructions [I] | Ticket only adds per-task facts; one source for commands |
| Ticket without tenant-isolation AC | Cross-tenant leak is the classic multi-tenant bug [I] | Standard AC3 in every data ticket |
| Vague UI ("looks good") | Devin "won't invent aesthetics" [S7] | Point at an existing page/component to mirror; states list; screenshot at set widths |

## 4. Epics, sub-issues, labels, ordering; avoiding shared-file edits

**Structure** [I, informed by S9, S10]: Epic issue = spec (outcome, design decisions, contracts) with a task list of sub-issues (GitHub sub-issues). Mirror spec-kit/Kiro: requirements -> design -> tasks [S9, S10]; the orchestrator writes the epic's requirements/design, then derives tickets. Each sub-issue is the template above.

**Layers and waves** (Kiro-style waves [S9]; the layering is [I]):
- Wave 0 (orchestrator or one agent, serial): shared contracts: DB migration/models, OpenAPI schema, router registration stubs, shared types, i18n keys, feature flag. Merge to `dev`; regenerate client once.
- Wave 1 (parallel): backend service/route logic per module; frontend screens per feature against the regenerated typed client (mock-free because contract exists); each owns disjoint directories.
- Wave 2 (parallel or serial): integration tests, e2e, cross-feature wiring.
- Barrier between waves = merge to `dev` + rebase.

**Labels** [I]: `agent-ready` (passes ticket checklist), `area:backend|frontend|db|infra`, `wave:0|1|2`, `size:S|M` (no L: split), `touches:shared` (serialize), `needs-human` (auth/RLS/security), `blocked`, `agent:in-progress`, `agent:pr-open`, `contract-change`. Query `label:agent-ready -label:blocked` to dispatch.

**Avoiding same-file edits** [S11 anecdotal + I]:
1. Declare Owns per ticket in advance; orchestrator checks the union for overlap before dispatch (a trivial script: glob each ticket's Owns, intersect).
2. Single-writer files: lockfiles, `pyproject`, router registries, `openapi.json`, generated client, shared conftest, i18n catalogs, CI. Only the orchestrator (or a dedicated serial ticket) edits them; agents propose changes in the PR description. Where registries are unavoidable, make them append-only per-module files (one file per module auto-discovered) so there is nothing to conflict on.
3. Generated artifacts: do not hand-edit; one regen after merges, or exclude from agent diffs and regenerate on `dev`.
4. DB migrations: Alembic multiple heads is the classic parallel collision. Serialize migrations (one migration ticket per wave) or pre-assign revision ordering/down_revision; the orchestrator merges heads. (Inference from how Alembic works.)
5. Test isolation: worktrees share test DBs/ports/caches [S11]; give each agent a distinct DB name/port via env, and limit concurrent gates (your memory notes: <=3-4 backend, 1 Playwright run at <=2 workers).
6. Merge serially, rebase each branch onto latest `dev` and rerun scoped checks before merge [S11].
7. Cap parallel width to what the reviewer can review; unreviewed PR queues recreate conflicts [I].

## 5. Review and verification loop (orchestrator)

**Make tickets self-verifying** [I, built on S1, S5, S7]: each AC maps to a named test or a command; DoD is a checklist the agent ticks in the PR; a PR template mirrors the DoD with fields for command output and AC -> test mapping. Enforce mechanically where possible: CI required checks, a Stop hook/`/goal` that blocks completion until typecheck/tests pass [S1], a CI script failing PRs that touch paths outside Owns, or modify/delete existing test files, or add skip/xfail.

**Reviewer checklist** (in priority order; [I] except where cited):
1. Scope: `git diff --stat` vs Owns list; any file outside it? Any unrelated refactor/docs/deps?
2. Test integrity: existing tests unmodified; new tests assert behavior (not mock-only, not tautological, no hardcoded expected values copied from implementation); no skip/xfail/`pytest.mark.skip`, no `if test` branches [S12]. Mutation sanity check: revert the production change and confirm the new tests fail.
3. AC coverage: each AC has a test; cross-tenant and error-path tests exist.
4. Evidence: pasted outputs are real, scoped, and recent; rerun the key command yourself or in CI rather than trust "all tests pass" [S1]. Use a fresh-context reviewer (e.g. `/code-review` in a separate subagent that never saw the author's reasoning) [S1]; review against the ticket/spec, not just for generic bugs [S1].
5. Contracts: API shape matches the pasted contract; generated client regenerated and typecheck clean; no invented endpoints/fields (grep every new symbol).
6. Multi-tenant safety: RLS policy present on new tables, tenant filter on queries, no raw SQL bypass, migration reversible, applied on clean DB.
7. UI: states (loading/empty/error), a11y, i18n, screenshots match the referenced pattern; run the app for a real check ("/verify" style) since tests/typecheck miss UI problems [S1, S5].
8. Fake-completion tells: TODO/pass/NotImplemented, broad `except`, commented-out code, "noticed but not done" empty while diff is surprisingly small, PR claims not backed by output.
9. Merge hygiene: rebased on latest `dev`, scoped checks green after rebase, no new Alembic head.
10. Feedback loop: put review comments as one batch (Copilot's "Start a review" batches feedback so the agent addresses all at once [S6]); if the same defect recurs across agents, fix the template/AGENTS.md rather than each ticket [I; S1 on hooks vs emphasis].

**Ticket pre-flight checklist for the orchestrator before labeling `agent-ready`** [I]: Could a new hire do this from the ticket alone? Are all ACs binary? Are all commands runnable as written (try them on `dev`)? Is Owns disjoint from all in-flight tickets? Are blockers merged? Is size S/M? Does it avoid the `needs-human` categories?

## 6. Caveats
- Sources S6-S10 are vendor docs; S11 is anecdotal; S12 is from search-result snippets only. Quantitative claims ("measurably matter") are mostly absent in public sources: Anthropic reports, e.g., a 30% query-at-end improvement for long-context prompts [S3] and a one-third cost cut from a scope prompt at max effort [S2], but no public benchmark isolates "ticket section X improves PR success." The ranking of principles above is therefore partly judgment.
- Model/version-specific advice in S2 is measured on Sonnet 5.5; Anthropic says to test technique claims against your own evals [S3]. Recommend a small pilot: run 5 tickets with the template, record first-PR acceptance rate, and adjust.
- Cursor background agents docs were not reviewed.
