# C0 · Import wizard: fix invalid rows, templates, contacts

Screens: IMX-02 (import wizard: choose type → upload → map columns → fix invalid rows → confirm →
result), ONB-04 (opens it). Decisions: ADR 0106 (validate, fix, confirm; templates from the kind
schemas), ADR 0107 (contacts import kind). Builds on ADR 0037 (imports), 0080 (AI switches),
0081 (paths). Migration `0056` (down `0040`). Acceptance: CORE_PRODUCT_CHECKLIST §6 step 2.

## Flow (before → after)

Before: upload → mapping proposal → `confirm-mapping` validated and created everything at once;
a bad row was a plain string error with no way to fix it.

After:

1. `POST /imports` (unchanged): upload, mapping proposal (deterministic first; the AI reader only
   for parties/products and only while Import column mapping is on).
2. `POST /imports/{import_id}/confirm-mapping`: a person's mapping; every row is **validated, not
   created**: `valid`, `invalid` (per-field errors: field, code, message from `copy`) or
   `duplicate` (existing record or an earlier row; a preview). Import → `validated`. Allowed
   again until something has been created (going back a step re-validates; fixes are kept).
3. `GET /imports/{import_id}/rows?status=invalid` (cursor pages, by row number): raw cells, the
   effective values per field, the fields a person changed, errors with the column they came from.
4. `PATCH /imports/{import_id}/rows/{row_number}` + `If-Match` (the row's version):
   `{values: {field: value}}` overrides cells by field (works for unmapped fields too);
   re-validated at once; audited; 409 on a created row, 412/428 on the version.
5. `POST /imports/{import_id}/confirm`: creates the `valid` rows through the Party/Product
   services (audit and events as manual entry), re-deciding duplicates against live data in row
   order, one savepoint per row. Idempotent: created rows are skipped, so confirming again
   creates nothing (and writes no audit). Invalid rows stay invalid (fix and confirm again).
6. `GET /imports/templates/{kind}?format=xlsx|csv|json`: generated from the kind's field spec
   (the same spec validation uses): headers that the deterministic mapper recognises, one
   synthetic example row (flagged `template_example` if left in), field notes (XLSX "Notes"
   sheet; JSON for the wizard's map step).

`GET /imports/{import_id}` and the confirm calls return the import with a typed `summary`
(counts per row status); rows come only from the paginated rows endpoint.

## Contacts kind (ADR 0107)

`kind=contacts`: company name and/or tax ID (+ optional country) link each row to an existing
party (tax ID first, then exact name/short name, then name without legal forms); no match,
several matches or an archived party is a row error on that field. Contact name required, at
least one of email/phone/WhatsApp; phones normalised with the party's country. Duplicate = same
party and same email or phone. Deterministic mapping only (the AI prompt covers parties and
products; contacts headers are covered by synonyms, the rest are mapped by hand).

## Data

Migration `0056`: `import_rows.version`, `import_rows.edits` (JSONB field overrides); row status
`error` → `invalid` + new `valid`; errors become `{field, code, message}` objects; import status
`validated`; kind `contacts`; summaries renamed. Backfill with FORCE RLS off inside the
transaction (ADR 0073 §5). No new tables.

## Tests

- Unit: kind specs ↔ constants and copy, templates (headers map deterministically; the example
  row validates apart from `template_example`; blanking a required field yields `required`),
  value builders with codes, contact link resolution, dedupe incl. contacts and in-file rows,
  mapping for contacts, endpoint wiring.
- Integration: rows list/filter/paging, PATCH (If-Match 428/412, 409 created row, 422 bad field,
  audit), confirm idempotency and re-confirm after a later fix, re-mapping, contacts, permission
  denials, cross-workspace 404s, migration data conversion.
- Acceptance (`tests/integration/imports/test_acceptance_ai_off.py`): AI switched off for the
  workspace; templates downloaded; 50 parties (XLSX) + 30 products (CSV) with 2 invalid rows;
  mapping by hand; list → fix → confirm; 50 + 30 exist; confirm again creates nothing; a contacts
  file links to those parties; no AI run recorded.

## Built (evidence)

- Endpoints (all `x-screens: IMX-02`, mapped in API_PLAN §14): `POST /imports/{import_id}/confirm`
  (new), `GET /imports/{import_id}/rows`, `PATCH /imports/{import_id}/rows/{row_number}`,
  `GET /imports/templates/{kind}`; `confirm-mapping` now validates only; `GET /imports/{import_id}`
  returns the typed summary without the row dump.
- Code: `app/services/imports/{kinds,templates,links,importers}.py` (new), `values.py` (row
  errors, a person's fixes, contacts), `dedupe.py` (reason codes, in-file rows, contacts),
  `mapping.py` (contacts synonyms and exact-only words), `app/services/import_service.py`.
- Tests: `tests/services/imports/test_{kinds,templates,contacts,importers}.py` and the updated
  `test_dedupe_values.py`; `tests/api/test_imports_endpoints.py`;
  `tests/integration/imports/test_{rows_and_fixes,contacts_import,migration_0056,acceptance_ai_off}.py`
  and the updated `tests/integration/test_imports_api.py`.
