# C7 · Reports: catalogue, data, exports, saved views

Branch `feat/reports` (Build 3 wave A). Migration `0058` (down `0057`). ADRs 0109–0111.
Scope: API_PLAN §14 report rows (`GET /reports`, `GET /reports/{key}`, `POST /exports {report}`,
`/saved-views` with `page=report:<key>`); CORE_PRODUCT_CHECKLIST §4.16, §4.17 (export), §6 step 12;
SCOPE_OF_WORK §8 C7 exit check ("the owner runs the P0 reports and exports them without Excel");
SCREEN_INVENTORY RPT-01…RPT-09. Builds on ADRs 0025/0044/0077 (who sees costs and amounts),
0076 (export jobs), 0081 (paths, x-screens), 0103 (ageing rates), 0045/0104/0105 (realisation and
incentives through packs), 0098 (customs declarations), 0071 (tracks), 0088 (fulfilment).

## What exists

List exports as jobs (`POST /exports {resource}` → Celery job → CSV/XLSX in object storage →
`GET /exports/{id}` signed link), saved views and view preferences per page, the ageing engine
(`/payments/ageing`, report rates), fulfilment per sales order, required documents per shipment,
realisation records and incentive claims, customs declarations with pack-defined labels, the
sandboxed HTML renderer + WeasyPrint for documents.

## What this branch adds

| # | Item | Where |
|---|---|---|
| 1 | Report catalogue (pure): each report's columns (type, unit/currency column, sensitivity, summable, sortable), filters (type, options), group-by options, default sort; parsing and validation of `filters`/`group_by`/`sort` | `app/core/report_constants.py`, `app/core/reports.py`, ADR 0109 |
| 2 | One SQL engine for every report: a per-report source query (set-based, no per-row queries), generic filters, keyset pagination over (group, sort column, row id) with NULLs last, group subtotals and totals in SQL per currency/unit (`GROUPING SETS`), exact `NUMERIC` money; base-currency columns at the ADR 0103 report rate | `app/repositories/reports/`, ADR 0109 |
| 3 | `GET /reports` (catalogue for the caller: permission + the workspace's pack; labels from the pack, e.g. "Shipping bill number", "e-BRC") and `GET /reports/{key}?filters=&group_by=&sort=&cursor=&limit=` for the seven P0 reports | `report_service.py`, `endpoints/reports.py` |
| 4 | Column visibility: cost columns (supplier, unit cost, balance cost, margin) only with `can_see_costs`; receivable/realisation/incentive amounts only with `finance:read` (ADR 0044). Hidden columns are absent from the catalogue, the JSON, sorting, grouping and every file | ADR 0110 |
| 5 | `POST /exports {report, filters, group_by, sort, format: xlsx\|csv\|pdf}` on the existing job: typed XLSX (numbers with currency formats, dates as dates, group subtotal and total rows, an "About" sheet with filters, time zone and FX rates), CSV (rows), PDF (sandboxed HTML → `PdfRenderer`/WeasyPrint). The job re-resolves the requester's visibility; the download re-checks it | `export_service.py`, `services/reports/files.py`, ADR 0111 |
| 6 | Saved report views: `/saved-views` and `/me/view-preferences/{page}` accept `page=report:<key>`; filters and group-by are validated against the catalogue | `view_service.py` |

## The seven P0 reports

| Key | Screen | Row | Highlights |
|---|---|---|---|
| `order-book` | RPT-03 | open sales-order line (confirmed / partially shipped, balance > 0) | ordered, cancelled, shipped (exact unit conversion), balance qty; balance value FC + base; latest ship date, days late; cost columns: supplier, unit cost, balance cost, margin % |
| `shipment-register` | RPT-04 | live shipment | four tracks + phase, ETD/ETA (tenant zone), parties (customer, consignee, forwarder, carrier, broker), booking, vessel, BL, containers, risk, value |
| `pending-documents` | RPT-05 | required document not approved/waived on an open shipment | owner, provider, stage, due date, overdue, days to due, ETD, document cut-off |
| `receivables-ageing` | RPT-06 | open invoice | days overdue, bucket, outstanding FC split into bucket columns, base at the report rate (rate + date per row); group by buyer = buckets by buyer in FC and base |
| `realisation-pending` | RPT-07 | export invoice with proceeds not yet received or not yet certified (pack with a realisation scheme) | shipping bill (pack labels), deadline from the pack period in force on the invoice date (SQL mirror of `deadline_months_for`), received, awaiting certificate, status |
| `incentives-pending` | RPT-08 | open incentive claim (pack with programmes) | programme (pack names), status, blockers, expected/claimed/received/pending, deadline |
| `export-register` | RPT-09 | issued export commercial invoice | SB number/date/port (pack labels), buyer, HS codes, FOB FC and base with the declaration's rate and date, BL, realised, certificate (e-BRC) |

## Migration 0058

- `exports`: `resource` CHECK + `report`; `format` CHECK + `pdf`; new nullable `report`
  (CHECK = `ReportKey`), `group_by`, `sort`; CHECK `(resource = 'report') = (report IS NOT NULL)`.
- `saved_views.page`, `view_preferences.page` CHECKs + the seven `report:<key>` pages.
- CHECK lists are extended from the live constraint; the downgrade removes only these values
  (and deletes report exports/views first so the narrower constraints hold).

## Tests

- unit: catalogue integrity (every column/filter/group/sort resolves; labels exist), parsing of
  filters/group/sort (types, unknown keys, hidden columns), keyset predicate and cursor binding,
  SQL deadline CASE vs `RealisationScheme.deadline_months_for`, XLSX/CSV/PDF writers (cell types,
  number formats, subtotals, formula injection), service visibility, endpoint wiring.
- integration (Docker): each report's rows, filters, grouping, subtotals and totals (exact,
  per currency), pagination (cursor across groups, no duplicates/gaps, bad cursor 400), tenant
  isolation of every report, cost and amount visibility (JSON and files), report availability by
  pack (404), query counts independent of row count, exports (XLSX cells, CSV, PDF/HTML, job
  visibility re-check, download re-check), saved views validation, migration 0058 composition.
- e2e (AI off, HTTP, data through the API): order-book, export-register, receivables-ageing and
  realisation-pending with filters and grouping, each exported to XLSX and the cells checked; a
  viewer gets no cost or amount columns in JSON or files.

## Not in scope

P1 reports (LC, sales, margin, freight, licences), scheduled emails (`/report-schedules`), charts,
Purser tools over reports (left: the catalogue is a plain service call when Purser needs it).

## Acceptance (evidence)

| Check | Evidence |
|---|---|
| The owner runs order book, export register, receivables ageing and realisation pending with filters and grouping, AI off, on data created through the API | `tests/integration/e2e/test_c7_reports.py` |
| Each exported to XLSX by the export job, stored in RustFS, downloaded through the signed link, cells checked (numbers with currency formats, dates as dates, totals) | same test; `tests/integration/reports/test_report_exports.py` |
| A viewer gets no cost or amount columns in JSON or files | same tests; `test_order_book.py::test_cost_columns_only_for_roles_that_see_costs` |
| Exact subtotals and totals per currency/unit; base totals blank while a rate is missing | `test_order_book.py`, `test_money_reports.py` |
| Cursor pages cover every row once (NULLs last, both directions), bound to their query | `test_order_book.py::test_keyset_pages_cover_every_row_once`, `test_registers.py` |
| No N+1: statement count constant as rows grow, every report | `test_report_isolation.py::test_statement_count_does_not_grow_with_rows` |
| Tenant isolation of every report | `test_report_isolation.py::test_every_report_sees_only_its_workspace` |
| SQL mirrors the pack's realisation deadline and the ageing base conversion | `test_report_sql.py` |
| Migration composes with parallel CHECK changes and downgrades only its own values | `test_migration_0058.py` |
| p95 < 300 ms on demo-sized data | Measured in-process on the test Postgres (60 orders × 3 lines, 60 shipments, 60 invoices, 25 requests per report, page of 50): p95 order book 82 ms (118 ms grouped), shipment register 86 ms, pending documents 27 ms, ageing 36 ms, realisation 57 ms, incentives 46 ms, export register 64 ms. Staging at full scale: TODO(verify) |
| Gate | `EXIMFLOW_REQUIRE_DOCKER=1 make check`: ruff, mypy --strict, import contracts (7 kept), 13,172 passed |
