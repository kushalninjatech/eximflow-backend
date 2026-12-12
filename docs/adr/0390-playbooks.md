# 0390 · Playbooks: task templates with relative due dates

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0074 (archive, not delete), 0081 (`/playbooks`)
- Screens: TSK-03 (TSK-04, the apply dialog, is the next ticket) · Build Map: BM-166

## Context

Operations teams repeat the same 10-20 tasks on every shipment ("VGM: 7 days before ETD, 10:00,
ops owner"). A workspace keeps those as playbooks and later applies one to a shipment. The frontend
screen TSK-03 already defines the wire shape; this ADR fixes how it is stored and who may use it.

## Decision

1. **Steps live in the playbook as a JSONB array.** A playbook is edited, versioned and applied as
   one unit and its steps are never queried alone, so a child table would only add joins and
   partial-update states. `steps` is validated by Pydantic on the way in (title, anchor, offset
   -365..365 days, hour 0..23 default 10, priority, assignee, checklist of at most 30 lines; 1..50
   steps per playbook) and read back through the same model.
2. **Step ids are server-set (UUIDv7).** On create every step gets one. On update a step sent with
   the id of a stored step keeps it; a step without an id, or with an id the playbook does not
   have, gets a fresh id (a client never picks an id); stored steps that are not sent are removed.
   The apply ticket can therefore rely on an id naming one step for the life of the playbook. The
   same id twice in one request is 422 `step_id_repeated`.
3. **Assignee** is `null` (unassigned), the literal `"owner"` (the shipment's owner, resolved when
   the playbook is applied) or a member's user id. A user id must belong to an active member when
   the steps are written (422 `assignee_not_member`); every steps PATCH re-checks every member assignee, unchanged ones included, so after a member is
   disabled a reorder or retitle returns 422 until that step is reassigned ("active member now");
   a member who leaves later is the apply
   ticket's concern (it falls back to unassigned and says so).
4. **Archive, not delete.** `DELETE` sets `archived_at` (204, `If-Match`). The live name is unique
   per workspace, case-insensitively (partial unique index, 409 `playbook_name_taken`), so an
   archived playbook's name is free again. An archived playbook is still readable by id (200);
   `PATCH` on it is 409 `playbook_archived` and `DELETE` on it is 404. There is no restore route
   in this ticket. `?include_archived=true` is for workspace admins (`records:archived`).
5. **Permissions.** Playbooks are workspace settings, so writes need `settings:manage`. Reads need
   `trade:read`, because the people who apply a playbook (operations) pick one.
6. **The `playbook` task source.** Migration 0491 adds `playbook` to the live `tasks.source` CHECK
   (read from the catalogue, not copied from an older migration) and `TaskSource.PLAYBOOK` exists
   now, so applying a playbook needs no migration. The downgrade removes only that value and
   refuses to run while a task has it. It lifts `FORCE ROW LEVEL SECURITY` on `tasks` for the
   count, because the owner role sees no rows under a forced policy when no tenant is set.
7. **Audit and events.** Every write records an audit row (field changes) and an event
   (`playbook.created`, `playbook.updated`, `playbook.archived`); events carry the name and the
   step count, never the steps. An update that changes nothing writes nothing and keeps the version.
