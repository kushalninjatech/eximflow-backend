# 0451 · Desk case read fields: record references, plan step states and finished steps

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0211 (desk runtime, cases and turns), 0075 (subjects registry), 0213 (approvals
  from desks)
- Screens: AI-03 (desk page case list), AI-11 (desk case) · Ticket: #411 (epic E05)

## Context

The case screen needed, on top of what `GET /desk-cases` returned, the record's reference and the
references of linked records, today's turn count against the daily cap, who paused the case, what
is happening to each plan step (waiting for a person, scheduled, under way...), the steps the desk
already finished, and a flat list of what each turn chose. Without them the frontend would join
four other endpoints per case.

## Decision

1. **Additive only.** No field is renamed, removed or retyped. `DeskCaseRead.open_items` widens
   from `OpenItemRead` to its subclass `DeskPlanItemRead` (same fields plus the state fields); the
   frontend adapter maps names (`key`→`id`, `deadline`→`due_at`...). Routes, permissions, status
   codes and error codes are unchanged (ADR 0211 §11).
2. **Derived at read time.** Every new field except `done_items` is computed when the case is
   read, from data that already exists: the subjects registry (`subject_ref`/`subject_label`,
   `links[].ref`/`label`), memberships (`paused_by_name`, `decided_by_name`), approvals, tasks and
   turns. A step's state (`OpenItemState`) is a read model, never stored, so it has no CHECK
   constraint (unlike every other desk value set).
3. **Approvals and tasks reach a step only through their dedupe key**, which the runtime writes as
   `desk:<case_id>:<candidate_id>` with `candidate_id = <item_key>:<kind>:<12 hex>`. With the
   case's prefix stripped, the key is split from the right (item keys may contain `:`); the kind
   must be a `CandidateKind` and the digest 12 hex characters, else the row is ignored. A row of
   another case never parses under this case's prefix. When several match a step, the newest by
   `(created_at, id)` wins.
4. **State rules** (first match wins), with `A`/`T` the step's newest approval/task, `L` the case's
   newest `completed` turn, `R` the result in `L` for the step and `S` the selected entry in `L`
   whose candidate is for the step:
   1. `waiting_for_you`: `A` pending with route `require_approval`, or `T` open
      (`OPEN_TASK_STATUSES`);
   2. `blocked`: a `depends_on` key still in the plan, `A` rejected or expired, or `R` failed or
      refused;
   3. `scheduled`: `S.defer_until` in the future (`scheduled_for`), or `R` waiting on a `wait`
      candidate whose `until` is in the future;
   4. `in_progress`: `A` approved (or pending under `auto_with_undo`), `R` enqueued or done, or the
      step is `waiting_on` a party;
   5. `open` otherwise.

   `next_action` is `S`'s candidate, else the step's first candidate in `L` by `(priority, id)`.
   A newest turn that was skipped, failed or stale is passed over for the newest completed one;
   with none, steps are `open` (or `blocked`) with no next action.
5. **`desk_cases.done_items` is the one stored addition** (JSONB, `NOT NULL DEFAULT '[]'`,
   migration 0581). The plan is recomputed every turn, so a finished step leaves no trace
   otherwise. `done_after` (`app/ai/desks/history.py`, pure) runs once, where a turn replaces the
   plan (`DeskRuntime._append`): keys in the previous plan and not in the new one are prepended
   with `done_at` (the turn's `finished_at`) and `done_turn_id`; keys back in the plan leave the
   list; the newest 40 (`MAX_DONE_ITEMS`) are kept. Stale and failed turns and the daily cap pass
   no plan and change neither list. No desk is registered on any environment yet, so there is no
   backfill.
6. **No N+1.** `_read_many` (list, get, pause, resume) runs one batched query per page for each
   lookup: links, month spend, turns today, newest completed turns (`DISTINCT ON (case_id)`),
   approvals (`desk_case_id IN …`, index `ix_approvals_desk_case_id`), tasks
   (`dedupe_key LIKE ANY(prefixes)`; RLS scopes it, no new index), subjects (one query per kind)
   and members. An empty page runs none of them.
7. **Names and references leak nothing.** Names come only from `MemberDirectory.by_ids`, which
   starts from the caller's RLS-scoped memberships: a user who is no longer an active member of
   this workspace (or of another workspace) reads as `null`. A linked record whose kind the caller
   can't read, whose kind the registry doesn't know (`desk_case_links.subject_type` is free text),
   or that isn't found has `ref`/`label` `null`; the link itself is still listed.

## Not in scope

Turn `mode` and dry runs (shadow mode is not in the runtime, ADR 0211 §12); the frontend's turn
result words (the backend keeps `CandidateOutcome` with `outcome_label`); a turn's `subject_ref`
and the cross-case turn feed (#67); desk overview counts (#67, which should reuse
`app/services/desk_case_view.py`); a composed descriptive label (`subject_label` is the registry
title, null for shipments); renames to the frontend's names; writing approvals or tasks; changing
planning, selection or wake logic; an index on `tasks.dedupe_key`; backfilling `done_items`.

## Consequences

- The case screen reads one endpoint per case and one per turn page.
- `done_items` grows only through the runtime; a person can't edit it.
- `tasks_for_cases` scans by dedupe-key prefix within the tenant; if desks ever create many tasks,
  an index on `tasks.dedupe_key` (text_pattern_ops) is the follow-up.
- Dedupe keys are at most 200 characters (`approvals.dedupe_key` and `tasks.dedupe_key` are
  `String(200)`; the runtime stores an approval's as `dedupe[:200]`), and the `desk:<case_id>:`
  prefix takes 42. A candidate id longer than 158 characters (an unusually long item key) is cut,
  its digest no longer parses, and the step reads with no approval or task (`open`,
  `proposed_by_desk: false`) rather than attaching to the wrong step. Item keys are short slugs
  today; a desk that needs long ones has to shorten them before this matters.
