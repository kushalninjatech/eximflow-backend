# 0398 · Calls and meetings log: edit, archive, follow-up task and a workspace-wide list

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0074 (archive, not delete), 0075 (subjects and the record framework), 0002 (the
  shipment coordinator is the one writer of a shipment's tasks)
- Screens: ENQ-05, INB-05 · Build Map: BM-165

## Context

Interactions (a call, meeting, visit or note logged on any record) existed since C1, but a logged
call could not be corrected or removed, its "next step" date was only text nobody was reminded of,
and there was no way to see "my calls this week" across records.

## Decision

1. **A log is a record of what happened.** Only its author edits it, and only within 7 days of
   `created_at` (`409 interaction_edit_window_closed` after that; older corrections go in a new
   note). Non-authors get `403 interaction_not_author`, whatever their role. The checks run
   record access (403/404), author (403), archived (409), window (409), then `If-Match` (428/412),
   so repeating a refused edit with an old ETag still gets the meaningful answer.
2. **Archive, never delete.** `DELETE` sets `archived_at` and bumps `version`; the author may do
   it at any time, and members with `settings:manage` may archive anyone's. An archived log is
   final (409 `interaction_archived` on edit or a second archive) and stays readable by id.
   `include_archived=true` follows the same admin-only guard as every archived listing.
3. **Follow-up task.** `InteractionCreate.create_task` with `next_step_at` creates one task on the
   same subject through `TaskService.create` (so a shipment's task goes through the shipment
   coordinator), titled `next_step` or "Follow up: <kind label>", due at `next_step_at`, assigned
   to the author; its id is stored in `interactions.task_id` (FK, `ON DELETE SET NULL`).
   `create_task` without `next_step_at` is `422 next_step_at_required`, and nothing is written.
   Editing `next_step_at` later moves the task's due date through `TaskService.update` while the
   task is still open and not archived; a done, cancelled or archived task is left alone, and
   clearing `next_step_at` leaves the task as it is. Archiving the interaction never touches the
   task. The task keeps its own life: the interaction's `next_step` text edits do not rename it.
4. **Workspace-wide list.** `GET /interactions` without a subject lists across records, filtered
   by `created_by` (`me` or a user id), `kind` (repeatable), `from`/`to` (calendar days in UTC,
   both inclusive, on `occurred_at`), `contact_id`, `include_archived`; only subject types the
   caller's role may read are included (the helper `TaskService.list` uses). With only
   `subject_type` the type must be readable (403 otherwise); with a type and an id the record is
   checked as before. Newest first, keyset paged. One record's list behaves exactly as before
   (plus archived logs are hidden).
5. **Concurrency and audit.** `VersionMixin` on `interactions`: `ETag` on every read and write
   response, `If-Match` on PATCH and DELETE. Each edit writes an audit row with field-level
   changes (`summary`, `outcome`, `next_step_at`, ...) and an `interaction.updated` event; archive
   writes `interaction.archived`. An edit that changes nothing writes nothing and keeps the version.
6. **Migration 0499** adds `version int NOT NULL DEFAULT 1` (existing rows backfill to 1),
   `archived_at`, `task_id` and the index `(tenant_id, created_by, occurred_at DESC)`; reversible.
   RLS already covers the table.

## Consequences

- `InteractionRead` gains `version`, `archived_at`, `task_id` and `created_by_name` (the author's
  name, null once they are no longer an active member). Existing fields and the `POST` and
  per-record `GET` behaviour stay.
- `from`/`to` are UTC days, not the workspace time zone; a screen that needs local days sends the
  matching UTC bounds (open question for the frontend ticket).
- Migration 0499 has `down_revision = "0301"`, not the reserved "0075": 0461 already builds on
  0075, so 0075 would have made a second head. `alembic heads` shows the single head 0499
  (orchestrator: update the reserved-id ledger).
- `include_archived=true` is admin-only (`RECORDS_ARCHIVED`, same guard as the tasks list), which
  the ticket did not state; an author cannot list their own archived logs. The frontend ticket
  should not offer an "archived" toggle to non-admins.
