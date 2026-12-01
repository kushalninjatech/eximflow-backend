# 0062 · Skills: versioned, eval-gated, with rollback; earned-autonomy suggestions API

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §10 (earned autonomy), §11.1 (procedural memory), §11.3, §16 M11

## Decision

1. **`skills` / `skill_versions`** (tenant RLS). A version holds a prompt template written by people,
   a tool allow-list (a subset of Purser's tools, validated), examples and an eval suite id, plus a
   SHA-256 of that content. Status `draft|active|retired`; eval status `not_run|passed|failed`.
2. **Eval gating.** `POST /skills/{id}/versions/{n}/evaluate` runs the version's suite
   (`app/ai/purser/evals.py`) through the real planner and router on a *sandbox* toolbox with canned
   synthetic data: no tenant records are read and no drafts are created. Cases check tools that must run,
   tools that must not run (every suite includes the injection case) and words the answer must contain.
   The result is stored with the content hash. `activate` refuses a version whose eval didn't pass or
   whose result is for other content; a CHECK constraint refuses an active version that didn't pass.
   Tests use the fake provider, so the suite is deterministic.
3. **Activation and rollback.** Activating retires the current version; `POST /skills/{id}/rollback`
   re-activates the newest earlier version that passed. A conversation created with `skill` runs with the
   active version's prompt and tool allow-list (the allow-list narrows the person's tools, never widens).
4. **Earned autonomy.** The approvals module already tracks per-policy stats and computes suggestions
   (ADR 0026 §10). `GET /automations/suggestions` lists them for the Automations screen (raise after N
   consecutive approvals without edits, lower after a rejection). They are suggestions only; a person
   applies one with `PUT /automations/{key}/policy`.
