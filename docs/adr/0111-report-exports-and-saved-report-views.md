# 0111 · Report exports on the export job; saved report views

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0076 (exports as jobs), 0052 (one HTML/PDF renderer), 0065 (OpenAPI), 0074
  (saved views archive)

## Decision

1. **One export mechanism.** `POST /exports {report, filters, group_by, sort, columns?, format}`
   (`format`: `xlsx`, `csv` or `pdf`) creates the same job as a list export (`resource =
   report`, `exports.report` names it — migration 0058 adds `report`, `group_by`, `sort`, the
   resource `report` and the format `pdf`, extending the live CHECK lists). A body names a list
   (`resource`) or a report, never both; PDF, `group_by` and `sort` are report-only (422).
   The row limit is `EXPORT_MAX_ROWS` (XLSX/CSV) and 2,000 for a PDF (422 above it, "export to
   Excel"). `GET /exports/{id}` returns the signed link as before; `GET /exports` lists them.
2. **The job walks the report engine** in keyset pages of 1,000 inside one tenant transaction and
   writes as it goes (spooled file):
   - **XLSX** (openpyxl write-only): numbers are numbers — money with a number format carrying
     the currency's minor units and code (`#,##0.00 "USD"`, `#,##0 "JPY"`), quantities with their
     unit, rates to 8 places — dates are dates, times the workspace's local time; when grouped, a
     bold heading per group and bold subtotal lines after it (one line per currency or unit, the
     first labelled "Subtotal (n)"), then the total lines; an **About** sheet lists the report,
     workspace, as-of date, generation time, time zone, base currency, each filter in words,
     grouping, sort, row count, every exchange rate used and any missing rate. Text that a
     spreadsheet would run is prefixed with `'`.
   - **CSV**: the rows (a group column first when grouped), exact decimals, ISO dates; no totals.
   - **PDF**: the same table as HTML from a fixed template through the compose module's
     sandboxed Jinja renderer (autoescape, no file system), then the `PdfRenderer` port —
     WeasyPrint in production, the HTML stand-in in tests (stored as `.html`, never mistaken for
     a PDF). A4 landscape, header repeated on each page.
3. **Saved report views** reuse `/saved-views` and `/me/view-preferences/{page}` with
   `page = report:<key>` (new `ViewPage` values); `filters` and `group_by` are validated against
   the catalogue (ADR 0110 §5). A report the workspace's pack lacks can't be saved there (404).

## Consequences

- Scheduled report emails (RPT-15, P1) can reuse the job: a schedule creates exports.
- TODO(verify): multipart upload through the storage port for very large files (as ADR 0076).
