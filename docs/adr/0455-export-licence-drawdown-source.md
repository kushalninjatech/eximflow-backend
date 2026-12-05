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
