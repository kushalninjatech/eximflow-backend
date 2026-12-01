# 0106 · Import wizard: validate, fix rows, confirm; templates from the kind schemas

- Status: accepted
- Date: 2026-12-01
- Amends: ADR 0037 ("Excel/CSV imports" §3-§5)
- Builds on: ADR 0074 (archive), 0080 (AI switches, manual twins), 0081 (paths, x-screens)

## Context

ADR 0037 imported in one step: confirming the mapping created every row that validated and left
the rest as plain-text errors nobody could fix. IMX-02 is a wizard (choose type → upload → map
columns → fix invalid rows → confirm → result), and the AI-off acceptance test (CORE_PRODUCT_
CHECKLIST §6 step 2) imports 50 parties and 30 products and fixes two validation errors in the
UI. People also need templates that match what we validate.

## Decision

1. **Mapping validates; a separate confirm creates.** `POST /imports/{import_id}/confirm-mapping`
   stores a person's mapping and validates every row (import status `validated`); nothing is
   created. Rows are `valid`, `invalid` (with errors) or `duplicate` (an existing record or an
   earlier row of the file). The mapping can be confirmed again until something has been created
   (going back a step re-validates every row; a person's fixes are kept, they are per field).
   `POST /imports/{import_id}/confirm` creates the `valid` rows.
2. **Row errors are structured**: `{field, code, message}` plus, on read, the `column` the value
   came from (none when a person typed it or no column is mapped). Codes are the shared
   validators' codes where a validator decides (`contact.email_invalid`,
   `contact.phone_invalid`, `hs.length`, `currency.unknown`...) with their `VALIDATION_MESSAGES`
   text, and import codes otherwise (`required`, `country_unknown`, `unit_unknown`,
   `role_unknown`, `not_yes_no`, `not_a_number`, `out_of_range`, `too_long`, `invalid`,
   `template_example`, `not_created`, and the contacts codes of ADR 0107), with text in
   `copy.IMPORT_ROW_ERRORS`. Values that used to be dropped or guessed without a word are now
   errors a person sees and fixes: a phone number that doesn't parse, a party type no word of
   which we know, a net weight or credit days that aren't numbers, and a tariff code of 5 or 7
   digits (a code that lost its leading zero in a spreadsheet).
3. **Fixing a row.** `PATCH /imports/{import_id}/rows/{row_number}` with
   `{values: {<field>: <text or null>}}`: each value overrides the mapped cell for that field
   (`null`/empty clears it); a field without a mapped column can be filled too. The original
   cells are never changed (they are what was uploaded). The row is re-validated at once.
   Concurrency: rows carry a `version` (`If-Match` required: 428 without, 412 when stale); the
   import row is locked for the change, so a fix and a confirm never interleave. A created row
   answers 409 `row_already_imported` (change the record itself); before the mapping is confirmed
   409 `mapping_not_confirmed`. Each fix is audited on the import (`row.<n>.<field>` from → to)
   with an `import.row_updated` event (row number and status only: event payloads reach the
   activity feed).
4. **Confirm is idempotent.** Rows are created through `PartyService`/`ProductService` (audit and
   events as manual entry), in row order, each in its own savepoint: a row the service refuses
   (e.g. a SKU taken meanwhile) becomes `invalid` with code `not_created` and the others go on;
   a database error still fails the whole request. Duplicates are decided again against live
   data at confirm (validation's are a preview), with ADR 0037's rules unchanged. Created rows
   are skipped, so confirming again creates nothing and writes no audit entry; a row fixed after
   a confirm is created by the next one.
5. **Pages, not dumps.** `GET /imports/{import_id}/rows?status=&cursor=&limit=` pages rows by row
   number with cells, effective values, edited fields and errors. `GET /imports/{import_id}` and
   both confirms return the import with a typed `summary` (counts per row status); the
   unpaginated `rows` array of ADR 0037 is gone (frontend not wired yet, ADR 0081's no-alias
   stance).
6. **Templates from the kind schema.** `app/services/imports/kinds.py` declares each kind's
   fields in template order with a synthetic example, the row-level required fields, the
   mapping-level requirements and whether the AI reader covers the kind. Labels and notes live in
   `copy`. `GET /imports/templates/{kind}?format=xlsx|csv|json` renders it: XLSX (data sheet with
   headers + the example row, a "Notes" sheet: column, required, what to enter, example), CSV
   (UTF-8 with BOM, headers + example), JSON (the field list for the wizard's map step). Tests
   tie the template to validation: every header maps deterministically to its field, the example
   row validates, blanking a required value yields `required`, and the spec's field sets equal
   `fields_for(kind)`. The example row is recognised by its identifying value and refused with
   `template_example`, so a forgotten example never becomes a record.
7. **Data.** Migration 0056: `import_rows.version`, `import_rows.edits` (JSONB), row status
   `error` → `invalid` plus `valid`, string errors → `{field: null, code: "invalid", message}`,
   summaries renamed, import status `validated`, kind `contacts` (ADR 0107). The backfill runs with
   FORCE RLS off inside the migration's transaction (ADR 0073 §5); no new tables.

## Consequences

- With Import column mapping off (ADR 0080) the flow is the same: the proposal holds only the
  deterministic matches and a person maps the rest in `confirm-mapping`; no model is called.
- Validation and confirm still run in the request transaction (ADR 0037 §5); very large files may
  move to a background task later. A fix re-reads the workspace's parties/products for dedupe.
- Duplicate reasons are user-facing text from `copy.IMPORT_DUPLICATE_REASONS` ("Same tax ID as
  row 2 of this file", "Same SKU as CUM-01").
