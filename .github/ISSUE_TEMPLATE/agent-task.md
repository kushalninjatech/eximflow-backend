---
name: Agent task
about: One ticket for one AI coding agent (see docs/agents/TICKET_STANDARD.md)
title: "[AREA] <imperative outcome>"
labels: ["type:task", "status:agent-ready"]
---
<!-- Every section is required. Write "None" rather than deleting a section. -->
**Epic:** #<epic> · **Size:** S|M · **Wave:** 0|1|2 · **Model:** sonnet|opus · **Build Map:** BM-<n> · **Screens:** <ids>

## 1. Outcome and why
<What is true when this is done, who benefits, why it matters. 2-4 sentences.>

## 2. Context you cannot see
**Decisions already made (do not re-decide):**
-
**Invariants and hazards that apply here:**
-
**Contract (exact):**
```
<tables / routes / payloads / status codes / error codes / events / screen fields>
```
**Read first (path - what to learn from it):**
-

## 3. Where to work
- **Worktree / branch:** `<worktree path>` on `t/<issue#>-<slug>` from `dev`
- **Owns:**
- **Append-only (delimited block `# --- #<issue> <title>`):** (not copy/deps/router/models: a new feature adds its own `app/core/copy/<feature>.py`, `app/api/deps/<feature>.py`, endpoint and model modules, #799)
- **Read-only:**
- **Do not touch:** everything else, and the single-writer files in TICKET_STANDARD §5
- **Reserved ids:** migration `<rev>` (down_revision `<head>`), ADR `<nnnn>`, permissions/events/timer kinds:

## 4. Acceptance criteria
- **AC1.** WHEN … THE SYSTEM SHALL …
- **AC2.** IF … THEN THE SYSTEM SHALL … (4xx, `code`)
- **AC3.** Tenant isolation: …
- **AC4.** Permissions: …

## 5. Non-goals
- No refactors outside *Owns*; no new dependencies; no docs or features beyond the ACs.
- Do not modify, delete, skip or xfail existing tests. If one conflicts with this ticket, stop and report.
-

## 6. Step-by-step plan
1.

## 7. Examples
```
<request/response JSON or UI walkthrough with synthetic data; edge cases>
```

## 8. Verification (run all; paste the tail of each output in the PR)
```
<commands>
```
**Tests that must exist:**
-

## 9. Dependencies
- **Blocked by:** # — pre-flight: `<command>`
- **Blocks:** # — contract they rely on:
- **Conflict risk:**

## 10. Definition of done
- [ ] Every AC met and mapped to a passing test in the PR description
- [ ] All §8 commands pass; output pasted
- [ ] Diff touches only *Owns* and append-only blocks
- [ ] No existing test changed, removed, skipped or xfailed; no stubs, TODO placeholders or hard-coded test values
- [ ] Migration (if any) uses the reserved id, is reversible, has RLS; one head on the branch
- [ ] Generated files regenerated with the repo's commands (`make openapi api-coverage`; API plan totals and `docs/reference/VERIFY.md` are not committed)
- [ ] Committed on the ticket branch (no push, merge or rebase)

## 11. Stop conditions
Stop and comment on this issue (do not guess) if the ticket contradicts code or an ADR, a needed change is outside *Owns*, a pre-flight check fails, or a check can only pass by weakening a test or rule.
