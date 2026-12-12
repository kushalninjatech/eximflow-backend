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

## Sales analysis (`sales`, #299)

Confirmed sales for a period by one dimension: product, category, buyer country, buyer,
salesperson, month or quarter. Each row has the number of orders, the quantity, the value in the
base currency, the value of the period compared with, the change and the row's share of the
period. Read permission is `trade:read` or `finance:read` (`_MONEY_READ`). Value, previous, change
and share are `Sensitivity.AMOUNTS`, so a trade-only reader sees names, orders, the last order
date and quantities. All countries (no pack requirement).

**What counts as a sale.** A sales order counts when it is live (not archived), its status is
confirmed, partially shipped, shipped or closed (a cancelled order is out), and its `confirmed_at`,
read as a local date in the workspace's time zone (`local_date`), falls in the window. A line
counts for its quantity less `cancelled_qty`. A line cancelled in full is out, and a part
cancellation prorates the line total. The value is the line's `line_total` (net of the line's own
discount) in the order currency. Header charges, freight, insurance and the header discount are
not spread over lines. An amended order is read on its current lines, which the amendment rewrote
(SO-04); its versions are history.

**Base value at the confirmation date.** Other reports convert at today's report rate. This report
converts each line at the rate of its own confirmation date: the ADR 0103 rule
(`payments.ageing.report_rate`) applied at that date, as a LATERAL subquery in the one statement.
The rule takes the latest live rate dated on or before the date and at most 31 days old, direct or
the inverse of the opposite pair. On the same date the preferred source wins
(reference, bank, manual), then a direct rate, then the newest record. Repositories can't import
services, so the source preference and the age limit are copied in `sources.py`. A hermetic test
pins them to the service constants. A line without a rate has no base value, and a row's value is
then blank rather than partial. So are every row's share and the total (`strict_total`). Hidden
currencies are not named in a missing-rates note, because the per-currency columns that note reads
do not exist in an aggregate.

**Periods.** `period` (date range, both ends inclusive) defaults to the current quarter to date.
Without a start it begins on the first day of its end's quarter. Without an end it runs to today,
or to its start when that is later. `compare` takes one value:
- `previous_period` (default) is as many days just before;
- `previous_year` is the same dates a year earlier (29 February becomes the 28th, as Postgres'
  `- 1 year`);
- `none` leaves `previous_base` and `change` null.

The maths is `sales_windows` in `app/core/reports.py`, pure and unit-tested. The defaults are
applied by the source, so they don't show in the response's `filters`.

Month and quarter rows line the previous window up with the current one by whole months
(`sales_month_shift`), so "2026-11" shows November and the matching month before it:
- `previous_year` moves a previous line 12 months (31 August 2025 shows under "2026-08").
- `previous_period` moves it by the months between the two starts, only when both start on the
  1st of a month (1 October to 31 December against 1 July to 30 September: 3 months, so 31 August
  shows under "2026-11", not "2026-12" as 92 days would put it).
- Otherwise month and quarter rows have no previous value: `previous_base` and `change` are null.
  This covers the default quarter to date (1 October to 1 December against 31 July to
  30 September), where a day-shifted window cuts months unevenly, and a `previous_year` period
  longer than a year, where the windows overlap and one line would belong to two months. The
  other dimensions compare as usual.

**Change, share, quantity.**
- `change = (value - previous) / previous × 100`, rounded to 2 places. It is null when previous
  is 0 or blank.
- `share = value / total of every row × 100` (a window sum), rounded to 2 places. It is null when
  the total is 0 or any row's value is blank.
- Both are computed from the exact sums. Rows round value and previous once to the base
  currency's minor unit, and totals add the exact helpers (`value_base_exact`,
  `previous_base_exact`) and round once.
- Quantities in different units are never added. A row's `quantity` (with its `unit`) is shown
  when every current line in it has the same unit, whatever the dimension. Otherwise it is null,
  so a product sold in KGM and TNE shows none. Totals add quantities per unit, as everywhere.
  `unit` is a visible column (hard rule 8: a quantity carries its unit), one more than the
  ticket's contract.
- A row whose current window is empty (sold only before) shows with 0 orders, value 0 and change
  -100%.

**Rows are aggregates: the group-by is a parameter.** The engine pages per-record rows and groups
them. Here one row is one dimension value, so the source aggregates by itself and the engine pages
the aggregated rows (row id = md5 of dimension and key, as a uuid). `Report.group_as_parameter`
marks this. `ReportService.prepare` turns the request's `group_by` into the `dimension` parameter
filter: the sent group, else a `dimension` filter, else the first group (product). It clears the
engine grouping, and copies every parameter filter into `ReportSqlContext.params`, which the
source reads. The engine is unchanged.
- The response's `group_by` names the dimension, its `groups` is empty, and totals cover every
  row.
- Because the dimension is a filter, a page link from another dimension is refused (the cursor's
  fingerprint covers filters), and an export job keeps the choice in its `filters`, so its file
  has the same flat rows as the screen.
- The catalogue still lists the seven group-by options (key `dimension_key`, label `dimension`).
- Filters on the rows (`country`, `category`, `salesperson`) are parameters too, applied to the
  order lines before aggregation.

**Engine limits (accepted for #299).**
- `country` and `salesperson` take one value each: the engine's country and user filters take
  one (allowed by the owner's amendment). `category` takes several, as the contract says: a
  parameter enum takes one value unless its `Filter.multiple` says otherwise (a #299 opt-in,
  also shown as `multiple` in the catalogue), and the source applies it with `IN`.
- `period` names the `last_order` column (the latest local confirmation date in the window, a
  visible date column) because every date-range filter of the catalogue targets a date column.
  The source applies it as a parameter.
- Sorting by a column sorts the aggregated rows (`-value_base` by default). For a trade-only
  reader the default falls back to `dimension`.

**Dimensions.**
- `product`: the line's product, labelled by its name.
- `category`: the product's category, labelled from `PRODUCT_CATEGORY_LABELS`.
- `country`: the buyer's country, labelled with its name from `countries`.
- `buyer`: the buyer's legal name.
- `salesperson`: the order's `salesperson_user_id` (below), labelled with the user's full name;
  orders with none are one "Unassigned" row.
- `month` (`YYYY-MM`) and `quarter` (`YYYY-Qn`): the local confirmation date.

**The salesperson (owner decision, 2026-12-05).** The salesperson is a member of the workspace
assigned to the buyer and copied onto each order, where it can be changed. It is not the order's
`created_by`: an admin often types orders for others, and no ERP reports by "created by". It is not
the commission representative `agent_id` (ADR 0411), who is an outside party with a commission
report of its own later. This follows Odoo, ERPNext, Business Central and SAP B1. They keep the
salesperson on the customer and copy it, editable, onto the order; Odoo uses the current user when
the customer has none. External agents are always a separate field (ERPNext Sales Partner, NetSuite
Partner). It also matches the product docs: `domain-lifecycle-and-entities.md` keeps the in-house
sales executive apart from the overseas agent and gives each party an account manager.
- `parties.salesperson_user_id` (migration 0538) is set on party create or update (`trade:write`).
  It must be an active member of the workspace (422 `salesperson_not_member`).
- `sales_orders.salesperson_user_id` (migration 0538) is set on create. A sent value (checked, or
  null for none) wins. Otherwise the order takes the buyer's salesperson while they are still an
  active member, else the creating member when their role is `sales`, else nothing. Opening-balance
  imports follow the same rule.
- The order's salesperson is changed by `PATCH` while the order is open (the order's usual rule),
  and the change is audited.
- Party and sales-order reads carry `salesperson_user_id` and `salesperson_name`. The name is
  looked up among the workspace's active members in one query per page, and is null for a former
  member.
- Existing parties and orders are not backfilled. Their orders are "Unassigned".
- Orders created by accepting a quotation (`QuotationService.accept`, outside #299) don't apply the
  default yet. They need the same rule there in a follow-up.

## Margin (#313, RPT-12)

Key `margin`, one row per live shipment. The figures are the shipment-costs and margin services' own
(`GET /shipments/{id}/costs`, `/margin`; ADR 0371), never a second formula.
- Both services work one shipment at a time, so the report runs them for each shipment its filters
  keep (`app/services/report_margin_freight.py`) and joins the results to the shipment query as a
  VALUES table; filtering, sorting, paging, grouping and totals stay in the engine. The shipments are
  chosen in SQL first (filters except `below_costed`, which is computed). A set above 500 shipments
  is refused (422 `report_too_large`: narrow the ETD dates, buyer, carrier or forwarder). Statements
  grow with the shipments worked out, within a fixed budget for each (a test asserts it).
- `revenue_base`: the invoiced revenue (invoices less credit notes plus debit notes), else the costed
  revenue. `costed_cost_base` / `actual_cost_base`: the sum of the margin's cost lines of each side
  (realised FX is not a cost line). `costed_margin` / `actual_margin`: the endpoint's percentages.
  `variance_base` = costed cost less actual cost (negative: it cost more); null unless both exist.
- `variance_driver`: the group with the largest absolute difference between actual and costed:
  `purchase` (product cost), `freight`, `local` (transport, port, customs broker, inspection), `fx`
  (the realised FX), `other` (insurance, bank charges, other); `none` when the variance is zero or
  unknown. Ties go in that order. There is no duties category, so the ticket's `duties` is `local`.
- Visibility: `revenue_base` needs `finance:read`; cost columns follow the cost field policy, margin
  columns the margin policy (ADR 0145). A caller without them gets neither the columns nor the
  filter `below_costed` or the group `variance_driver`.
- The `buyer` filter takes one party (the engine's party filters take one id).
- Default window (both reports): a request without an ETD filter gets the last 90 days up to today
  in the workspace's time zone, plus shipments with no ETD yet; the window is returned in the
  response's `filters` (`etd`), and an ETD filter of the request replaces it. The 500-shipment limit
  applies to what the window or filter keeps.
- Each column follows its own policy: the services run without field hiding and the report
  removes the columns a caller may not see before they are selected (never null-filled). A
  caller who may see costs but not margins gets the cost, variance and revenue columns and no
  margin column or `below_costed` filter, and the reverse.
- `variance_base` = costed cost less actual cost, plus the realised FX (a gain adds, a loss takes
  off); the groups of `variance_driver` are built from the same margin cost lines (bank charges and
  port charges fall in `other`) and the FX, so they add up to it. An FX loss with equal costs makes
  `fx` the driver.

## Freight (#313, RPT-13)

Key `freight`, one row per live shipment.
- `lane`: `pol → pod` codes. `carrier` and `forwarder` come from the current booking (the shipment's
  own forwarder first). `mode` filter: `sea_fcl`, `sea_lcl` (sea, not FCL) and `air`.
- `teu`: live containers by the ISO 6346 size code's first character: 2 is 20' = 1 TEU; 4, L and M
  are 40', 45' and 48' = 2. A container without a size counts 0.
- `freight_base` and `local_base`: the actual amounts of the shipment-costs read in the freight group
  and the local group (transport, port, customs broker, inspection), base currency; null when nothing
  was billed there. `per_teu_base` = `freight_base / teu`, null when TEU is 0.
- `transit_days`: the ARRIVED milestone's date less the SAILED milestone's (local dates), null until
  both exist. `on_time`: ARRIVED at or before the shipment's `baseline_eta`; null until both exist.
- Same engine, limits and visibility rules as the margin report. Grouping is by choice (`lane`,
  `carrier`, `forwarder`, `etd_month`); the engine has no default group.

## Licence obligations (`licences`, #314, RPT-14)

Each live duty-relief licence (the E09 ledger, ADR 0376) with the export obligation required,
fulfilled and left in the base currency, percent fulfilled, the obligation deadline and status.
Read permission is `trade:read` or `finance:read` (`_MONEY_READ`); the three amounts are
`Sensitivity.AMOUNTS`. Default sort: the obligation deadline (`eo_deadline`), earliest first.

**Pack-driven.** The report exists only where the workspace's pack defines duty-relief
programmes (`ProgrammeKind.RELIEF`: IN Advance Authorisation, EPCG, EOU/SEZ; the EU's inward
processing and the rest; UAE, US, Vietnam...). `pack_terms` fills `PackTerms.licence_programmes`
from the pack; `Report.requires_licences` makes `available` refuse it with an empty list (404
`not_available`, as the realisation and incentive reports), and `resolve` narrows the `type`
options to the pack's own programmes. It is not a `ReportRequirement` of its own (the catalogue
test fixes that set). The catalogue's own `type` options are every pack's relief programmes, built
from the pack registry (hard rule 9: the core names none); terms not built from a pack (no
`licence_programmes`) follow `incentives`, since a relief is a kind of incentive programme. The
`type` codes are the pack's programme codes (`ADVANCE_AUTHORISATION`, not "AA").

**Values are the ledger's.** `eo_required_base` is the licence's `eo_required_value`;
`eo_fulfilled_base` is the sum of its `export` links' values, the very aggregate of
`ReliefRepository.fulfilled` (which `GET /licences/{id}` shows as `eo_fulfilled_value`), as a
LATERAL subquery in the one SELECT. `eo_balance_base` is required less fulfilled, never below
zero. `fulfilled` is fulfilled / required × 100 to two decimals in the licence's own currency
(blank when nothing is required; above 100 when over-fulfilled). Status and deadline are the
ledger's columns. A test compares each row with the licence endpoint.

**Base currency.** Licences are kept in their own currency; the three amounts convert at the
report rate (`to_base`, totals from the unrounded `*_exact` values, ADR 0109 §4). A missing rate
leaves the row's amount blank and the totals blank (`strict_total`). The contract has no
licence-currency column, so `base_of` is unset and the missing-rates note doesn't name it.

**Migration 0905.** The ticket expected none; the report keys and view pages are CHECK-constrained,
so `exports.report` gains `licences` and the saved-view and view-preference pages gain
`report:licences` (the pattern of migration 0835).

**Golden questions.** The report-question golden set (`evals/synth/report_questions.py`) gains 20
IN questions for the report; the set grows to 320 (owner-approved premise edit on #314).
