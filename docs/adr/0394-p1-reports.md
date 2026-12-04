# 0394 · P1 reports on the report engine

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0109 (catalogue and one-SQL engine), 0110 (columns by role), 0111 (exports and
  saved views)
- Screens: RPT-10 (`/reports/lc`) and the RPT-02 viewer · Build Map: BM-173

The P1 reports (lc, sales, margin, freight, licences) are added one ticket at a time; each ticket
appends its own section below. Every one is a `Report` in `app/core/reports.py` plus one source in
`app/repositories/reports/sources.py`; the engine is not changed.

## LC register (`lc`, #295)

Every letter of credit with amount, drawn, balance (LC currency and base), latest shipment date,
expiry, presentation days and status. Read permission is `trade:read` or `finance:read`
(`_MONEY_READ`); amounts are `Sensitivity.AMOUNTS`, so a trade-only reader sees the LCs without
the amount columns. All countries (no pack requirement).

**Drawn (`utilised`).** The same definition as `GET /letters-of-credit/{id}/utilisation`
(`drawn_amount`): the sum of the LC's bank submissions in a drawn status (`DRAWN_STATUSES`, the
filter of `LCTradeRepository.totals`) plus `opening_drawn_amount`. It is a LATERAL aggregate in
the one SELECT, not a second query per row. The status list is the shared constant; a test checks
the report against the endpoint for each LC so the two cannot drift. `balance = amount - utilised`
(the tolerance is not added, unlike the endpoint's `balance`, which is measured from the maximum
amount); `balance_base` converts it with `to_base` at the report rate (a missing rate shows in
the engine's missing-rates note).

**Buyer / applicant.** `buyer` ("Applicant") is a text column. It is the customer of the LC's
linked sales order (the order named on the LC, else its oldest live sales-order link); with no
linked order it shows the first line of the free-text `applicant` (MT700 field 50). The engine has
no party column type, so the name is text and the customer's id is the hidden `buyer_id`, which
the `buyer` filter (type party) compares. Grouping by buyer uses a text key: the customer id, or
`applicant:<first line, lower case>` for LCs without an order, so the same applicant text groups
together. `bank` is the first line of `issuing_bank` (MT700 51a).

**Deadline columns.** The engine has no deadline column type; `latest_shipment` and `expiry` are
date columns, as the other reports show deadlines. `presentation_days` is an integer. The engine
has no per-column "hidden by default" flag, so that is the viewer's choice.

**Status and cancelled LCs.** LCs are never archived (the record has no archive); a cancelled LC
is the removed one. The `status` filter defaults to every status except `cancelled` when the
request doesn't send one (`Report.default_filters`, applied in `parse_request`), so cancelled LCs
appear only when the filter names them. The default shows in the response's filters and in saved
views and exports built from the request. Both import (applicant) and export LCs are listed.

**Why not the engine.** The source cannot see the request's filters, so the default status filter
lives in the catalogue, the one place that already validates filters; the engine and the service
are untouched.

**Engine limits (accepted for #295).**

- The `buyer` and `currency` filters are single-valued (the engine's party and currency filters
  take one value), while the ticket's contract says "multiple". `status` takes several.
- Grouping by currency would fold the group into the total: GROUPING SETS over the very column
  that splits the money sums double counts. The LC register therefore groups on a `currency_group`
  key (`upper(currency)`, an expression of its own) instead of the `currency` column.
- The existing currency groups (receivables ageing, realisation pending) may have the same double
  count; they are left alone and become a follow-up ticket.
- Default sort is `expiry` ascending. The contract says "then lc", but `Sort` holds one column, so
  ties fall back to `row_id` (UUIDv7, creation order), not the LC number.
- Request parsing: `Report.default_filters` and its use in `parse_request` are a small change to
  shared engine code (every report's requests, and dashboard widgets, which store the parsed
  filters, so a widget on the LC register stores the default status list). It is fenced as #295
  and covered by `tests/core/test_lc_report_catalogue.py`.

**Applicant.** For import LCs (the workspace is the applicant) the Applicant column shows the
workspace's own company from the free-text `applicant`, unless a sales order links a customer.
`lc` (the number) is empty for application drafts that have none yet. Both directions are listed.

**Labels.** Column, filter and group labels are set on the LC report's own objects, not in the
shared `REPORT_COLUMNS`, `REPORT_FILTERS` and `REPORT_GROUPS` dicts, which are keyed by name for
all reports (a later sales or margin report with a `buyer` column keeps its own wording).
