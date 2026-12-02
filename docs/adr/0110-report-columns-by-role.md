# 0110 · Who sees which report columns

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0025 (cost and margin visibility), 0044 §6 (receivable amounts), 0077 (roles),
  0089 amendment 1 (`costs_hidden`)

## Decision

1. Every report column has a sensitivity: none, **costs** (supplier, unit cost, balance cost,
   margin — `can_see_costs`: finance or trade writers) or **amounts** (receivable, realisation and
   incentive money, the FX rates behind base amounts — `finance:read`, ADR 0044 §6). Customs
   values (FOB on the shipping bill) and customer prices are visible to every reader, as in their
   own modules.
2. A column the caller may not see is **absent**, not null: from the catalogue, the JSON rows,
   totals and group subtotals, the allowed sorts, filters and groupings (asking for them is a 422
   — unknown, so nothing is confirmed), and every file. The engine doesn't select it at all.
3. Reports themselves need `trade:read` (receivables and post-shipment money: `trade:read` or
   `finance:read`); all seven fixed roles may open them. Ops and viewers get the ageing,
   realisation and incentive reports without amounts (buckets, deadlines, statuses, counts).
4. **Exports** are checked three times: at the request (the requester's visible columns only;
   a hidden column asked for by name is a 422), when the job runs (the requester's *current*
   membership: a column they may no longer see is left out of the file and recorded on the
   export's audit entry as `columns_left_out`; a member who left or was disabled gets no file),
   and at download (`GET /exports/{id}` answers 403 `costs_hidden` while the file holds a column
   the caller may not see).
5. **Saved views**: a personal view is checked as its owner sees the report; a team view (and a
   team default) as every member sees it — no cost or amount filters, groups or sorts — so a
   shared view opens for everyone.

## Consequences

- A role change takes effect on the next request, the next job and the next download; files
  already downloaded are outside our control (as for any export).
