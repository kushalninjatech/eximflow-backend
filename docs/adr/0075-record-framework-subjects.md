# 0075 · The record framework: one subject registry for files, tasks, comments, history, interactions and search

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0002 (shipment tasks stay with the coordinator), ADR 0040 (document subject columns)

## Context

Every record page (W-02) has the same side panels: files (W-07), tasks (TSK-02), comments with
@mentions (W-08), history (W-06) and logged calls and meetings (ENQ-05, INB-05). Before this,
tasks existed only under a shipment and files only through a document's shipment/order columns.

## Decision

1. **Subject registry** (`app/core/subjects.py`): `SubjectType` lists every record kind that can
   carry sub-resources (party, product, requirement, quotation, sales_order, purchase_order,
   shipment, document, letter_of_credit, invoice, payment, message_thread, task), with the
   permission to read and to write its sub-resources. Values equal the `subject_type` each module
   already writes to `audit_log`/`domain_events`. `SubjectRepository` knows each kind's model,
   reference, title and archive column.
2. **One access check** (`SubjectAccess`): role permission for the kind first (403), then
   existence in the caller's workspace (404; under RLS a record of another workspace is
   indistinguishable from a missing one), then for writes "not archived" (409). A task's access
   is its record's. Generic endpoints take `subject_type` + `subject_id`; `subject_type` is an
   enum (422 for anything else). Notifications, search and lookup only ever show kinds the reader's
   role may read.
3. **Tasks on any record.** The `tasks` table gains `record_type`/`record_id` (the record the task
   lives on; the API calls it the task's subject), priority, `remind_at`, `version` and
   `archived_at`; checklist lines live in `task_checklist_items`. The older `subject_type`/
   `subject_id` columns keep their meaning ("about": the booking of a cut-off reminder, a
   follow-up) and appear as `about_type`/`about_id`. A task on a shipment is still written by the
   `ShipmentCoordinator` (`TaskAdded`/`TaskUpdated`), whichever API is used, so the shipment's
   version, events, risk and closed-shipment rules hold; a coordinator insert that sets only
   `shipment_id` gets the shipment as its record through a column default, and a CHECK keeps the
   two consistent. `/shipments/{id}/tasks` is unchanged and shows the same rows as
   `GET /tasks?subject_type=shipment&subject_id=…`. Reminders are `task.reminder` timers (dedupe
   key per reminder time; a moved or closed task makes the old timer a no-op).
4. **Files on any record** are documents (stored, scanned, versioned and rendered by
   `DocumentService`) plus a `file_links` row (subject, label, archived on unlink). Documents
   whose own shipment/sales-order/purchase-order column names the record are listed as its files
   too. Uploads through `/files` are attachments: they don't get a trade-document subject column,
   so they never enter required-document or check logic by accident.
5. **Comments** keep each replaced text in `comment_revisions`; only the author edits, the author
   or an admin removes (archives). Mentions must be active members. Comment text never enters
   the audit log (`body` is a masked field) or event payloads (the activity feed is
   workspace-wide).
6. **History.** `GET /audit?subject_type=&subject_id=` is open to whoever may read that record
   (the workspace-wide log still needs `audit:read`) and every entry carries `diffs`: the
   module's `changes` normalised to `[{field, label, old, new, masked}]`. Writes that recorded no
   field changes now do: party/product creation, contact and address edits, archive and restore,
   templates, saved views.
7. **Lookup and search.** `GET /lookup?ref=` matches numbers exactly (case-insensitive): shipment,
   quotation, sales order (also PI and customer PO numbers), purchase order, invoice (also PI and
   buyer reference), LC, document numbers, booking, container and BL numbers (leading to their
   shipment), SKUs and bank references. `GET /search?q=&types=` ranks `pg_trgm` similarity plus
   exact (+2) and prefix (+1) boosts, one hit per record, with an offset cursor capped at 500.
   GIN trigram indexes are added on the numbers of quotations, sales/purchase orders and invoices
   (parties and products had them).

## Consequences

- Adding a subject kind is one enum value + one registry row + one `SubjectRepository` row, and a
  migration for the CHECK constraints on `comments`, `file_links` and `interactions`.
- Shipments, bookings and containers have no trigram index yet (their tables are being reworked
  in parallel); lookups on them use the tenant index and an `upper()` comparison.

## Amendment 1 (2026-12-01): one task API, ADR 0081 paths

- §3: `/shipments/{id}/tasks` is no longer "unchanged". ADR 0081 deferred its rename to this work:
  `GET/POST /shipments/{shipment_id}/tasks` and `PATCH /shipments/{shipment_id}/tasks/{task_id}`
  are removed without aliases (404). A shipment's tasks are `GET /tasks?subject_type=shipment&
  subject_id=…`, created with `POST /tasks {subject_type: shipment, …}` and changed with
  `PATCH /tasks/{task_id}` + `If-Match` (the task's ETag, not the shipment's). Writes still go
  through `ShipmentCoordinator` (`TaskAdded`/`TaskUpdated`), so the shipment's version, events,
  risk and closed-shipment rule (409 `shipment_closed`) are unchanged; the shipment detail keeps
  `open_tasks`. Tasks that automations add through the coordinator (timers, tracking, the
  exception planner) appear in the same list.
- Paths follow ADR 0081: `/tasks/{task_id}/checklist-items/{checklist_item_id}` (was
  `/checklist/{item_id}`), `/file-links/{file_link_id}` (was `/files/links/{link_id}`), and the
  new restore routes use `{rule_pack_id}` and `{document_template_id}`.
