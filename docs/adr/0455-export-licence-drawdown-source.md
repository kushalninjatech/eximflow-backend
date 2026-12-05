# 0455 · Export licence drawdowns: who wrote each one, fully shipped lines, register search in SQL

- Status: accepted
- Date: 2026-12-05
- Extends: ADR 0284 (export controls: classifications, licences, drawdowns, checks)
- Screens: SO-02i (order export-control tab), ECL-01 (licence register) · Ticket: #500 (epic E06)

## Context

Follow-ups from #116 and #115. The customs clearance hook gave back, on a cancelled export
declaration, every live drawdown of the shipment that had a shipment line: a drawdown recorded any
other way against the same line would have been given back too. The order's export-control tab
showed a fully shipped line as `licence_insufficient` once its own shipment had used the licence
up. The licence register applied `q` and a member's entity scope in Python, walking the whole
register page by page.

## Decision

1. **A source marker on every drawdown.** `export_licence_drawdowns.source` (VARCHAR(16), NOT
   NULL, CHECK `source IN ('clearance', 'manual')`, migration 0583). The clearance hook writes
   `clearance`; anything else is `manual`. The default is `manual` on purpose: a row of unknown
   origin is never given back by the hook. Rows stay immutable except `reversed_at` (ADR 0284 §3).
2. **The hook gives back only its own rows.** On a cancelled export declaration (and no other
   cleared one on the shipment) it reverses the shipment's live `clearance` drawdowns; `manual`
   rows keep `reversed_at = null` and stay in `value_used`/`quantity_used`. When drawing, the hook
   still treats every live drawdown of a licence and line (any source) as already drawn. The
   migration backfills `clearance` on rows with a shipment line: exactly what the hook wrote and
   reversed until now.
3. **A fully shipped line is ok.** On the order tab a line's quantity is what is left to deliver
   (shipped lines that drew the licence are netted). When nothing is left and the decision names a
   licence, the line is `ok` with that licence and takes none of its balance, even if the licence
   is now exhausted or expired. A line with anything left on an exhausted licence stays
   `licence_insufficient`.
4. **Register search in SQL.** `ExportLicenceRepository.search` takes `entity_ids` (a member's
   scope; empty finds nothing) and `q` (case-insensitive `ILIKE`, `%` and `_` literal, on the
   number, authority, general licence name, any end user's name and any item code), with the same
   (created_at, id) descending keyset, so cursors are unchanged. The list makes one query per page.
   `licence_service.matches` stays as the Python reference of the same match.

## Consequences

- `DrawdownRead` gains `source` (last field) in `GET /api/v1/export-licences/{id}`.
- A manual drawdown route or a post-clearance give-back (#510) can rely on the marker: the hook
  never touches `manual` rows.

## 5. Giving back and recording by hand (#510)

Owner decision (2026-12-05, #510, option B): a person with approval rights gives a drawdown back
from the licence with a written reason, audited; the customs declaration is not changed (it really
was cleared, ADR 0098). Not built: a "goods didn't leave" customs step (option C, later per
country) or cancelling cleared declarations (option D, refused).

1. **Two routes on the licence (ECL-02).** `POST /export-licences/{id}/drawdowns/{drawdown_id}/reverse`
   (`trade:write` on the route, `approvals:decide` in the service, 403
   `drawdown_reverse_forbidden`) gives back a drawdown of either source; `POST
   /export-licences/{id}/drawdowns` (`trade:write`, optional `Idempotency-Key`) records a `manual`
   drawdown in the licence's currency and unit with a note. Both take `If-Match` with the licence's
   ETag, lock the licence then the drawdown, and check 403 → 404 → 409 (`subject_archived`,
   `drawdown_already_reversed`) → 412, so a retried give-back with the old ETag gets the 409.
2. **Rows stay immutable except the reversal fields.** Migration 0586 adds `reversed_by`,
   `reversal_reason` and `note` (nullable, no backfill; the hook's past reversals keep nulls) and
   CHECK `reason_needs_reversal`. Amounts are never edited: a mistake is given back and recorded
   again (ADR 0284 §3).
3. **Balances.** A give-back lowers `value_used`/`quantity_used` by the row's amounts, never below
   zero (the hook's rule); a by-hand drawdown raises them and may pass a cap (the licence then
   shows `exhausted`). Both bump the licence `version`, audit an `UPDATE` with the used amounts
   from/to, and emit the hook's `export_licence.drawdown_reversed` / `export_licence.drawn` payload
   plus `by_hand: true` and the `reason` or `note`.
4. **The hook never re-draws what a person gave back.** `draw()` treats a (licence, shipment line)
   pair with a `clearance` drawdown whose `reversal_reason` is set as already drawn, so a later exit
   event or a replayed clearance on the same declaration draws nothing; the person records the right
   use by hand. The hook's own reversal (a cancelled declaration) leaves `reversal_reason` null, so a
   re-cleared shipment draws again as before.
