# 0109 · Reports: one catalogue, one SQL engine

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0076 (exports), 0103 (ageing in base currency), 0105 (realisation periods), 0081
  (paths, x-screens); CORE_PRODUCT_CHECKLIST §4.16; SCREEN_INVENTORY RPT-01…RPT-09

## Context

C7 needs seven P0 reports (order book, shipment register, pending documents, receivables ageing,
realisation pending, incentives pending, export register) with filters, group-by, exact subtotals
and totals, cursor pagination, XLSX/PDF export and saved views, at p95 < 300 ms on demo data. P1
adds five more. Building each as its own endpoint and file writer would repeat paging, totals,
visibility and export logic seven (then twelve) times.

## Decision

1. **A catalogue, pure data** (`app/core/reports.py`). Each report lists its columns (type —
   text, ref, date, datetime, money, quantity, integer, rate, percent, boolean, enum — the column
   holding a money column's currency or a quantity's unit, or the base currency; who may see it;
   whether it sums; whether it sorts), filters (party, product, shipment, user, enum, currency,
   country, port, date range, flag, text search; a *parameter* such as the FX rate source),
   group-by options (a key column and a label column) and a default sort. `GET /reports` returns
   it for the caller; the same definitions validate `filters`, `group_by` and `sort` (422 with a
   `code`), saved views and export requests.
2. **One source query per report** (`app/repositories/reports/sources.py`): a set-based SELECT
   whose labelled columns are the catalogue keys plus `row_id`, the ids reference columns link
   to and helper columns for filters and groups. Derived values are SQL: shipped quantities
   converted to the order line's unit with the exact UN/ECE factors (rounded to 4 places; units
   of another dimension are listed, never guessed), balance values rounded once to the currency's
   minor unit, ageing buckets with the payments module's own `bucket_expr`, the realisation
   deadline as a CASE built from the pack's `RealisationPeriod`s (tested equal to
   `deadline_months_for` + `add_months` over two years of dates), per-row subqueries as LATERAL
   joins or correlated scalars inside the one statement.
3. **One engine** (`app/repositories/reports/engine.py`): filters apply to the source's columns
   (dates on datetime columns compare the workspace's local day); pages are keyset over
   (group key, sort column, row id) with NULLs last in both directions; the cursor carries a
   fingerprint of report, grouping, sort and filters, so a link from another query is a 400.
   Totals, and the subtotals of the groups on the page, come from one aggregate per unit
   dimension (`GROUP BY GROUPING SETS ((group, dim), (dim))`): money never adds across
   currencies, quantities never across units. A statement count test holds it constant as rows
   grow.
4. **Base currency and rounding.** Base columns convert at the ADR 0103 report rate (most recent
   within 31 days, direct or inverse, source preference; `rate_source` parameter). The rounding
   rule is `payments.money.round_money`: half up (ties away from zero; Postgres `round(numeric)`
   is the same for the non-negative amounts reports show) to the currency's ISO 4217 minor unit,
   2 when unknown. **Every displayed figure is rounded once from exact values**:
   - a row's base amount is `round(row amount × rate)`, its prorated balance value
     `round(line total × balance ÷ quantity)` — never a rounded value rounded again;
   - a group subtotal or total adds the *unrounded* values (each such column carries its exact
     value in a helper column of the source, `<key>_exact`) and rounds the sum once, per
     currency (or once in the base currency for base columns).
   So the receivables-ageing report's totals equal `GET /payments/ageing` to the minor unit, in
   each currency and in the base currency, ungrouped, by buyer and per bucket (the ageing engine
   follows the same rule, ADR 0103 amendment 1); `tests/integration/reports/test_report_rounding.py`
   builds rows whose conversions end in half a minor unit, across buckets and currencies, where
   rounding per row (5970.65) or per bucket (5970.68) differs from rounding once (5970.67), and
   asserts the equality. The consequence is the usual one: the row figures of a column need not
   add up to its total to the last minor unit (the total is the exact figure, rounded once);
   files show both as computed. A base total is blank while any row lacks a rate
   (`missing_rates` names the currencies; never a partial total); the rates used are returned and
   printed in files. Stored amounts (outstanding, invoice values, declared values, incentive
   amounts) are summed as stored — they are already at the minor unit.
5. **Jurisdiction from the pack** (hard rule 9). Labels for the declaration number, date, office
   and declared value, the cleared event and the realisation certificate come from the
   workspace's country pack (India: "Shipping bill number", "Port code", "FOB value", "e-BRC
   number"); incentive programmes and their names too. A report a pack has no use for
   (realisation pending without a realisation scheme, incentives pending without programmes) is
   not in the catalogue and is 404 there; the export register drops its realisation columns.
6. **Requests.** `GET /reports/{key}?filters=<JSON object>&group_by=&sort=[-]col&cursor=&limit=`.
   Filters are one JSON object so a saved view, an export body and the URL carry the same thing.
   Dates are the workspace's today; times are returned in its zone.

## Consequences

- A P1 report is a catalogue entry, a source query and tests; paging, totals, visibility,
  exports and saved views come with it.
- Sorting by a computed column (balance, days late) scans the filtered set; fine at demo and
  mid-size volumes. TODO(verify) on staging: p95 at full scale (500 tenants) for the register
  reports; partial indexes on `invoices (tenant_id, issue_date)` may be needed.
- Requirement statuses are read as stored (the coordinator refreshes them on every proposal);
  a document changed outside the coordinator shows after the shipment's next refresh.
