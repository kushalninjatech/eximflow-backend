# 0733 · Tally master read-back: renames followed, new ledgers and stock items matched

- Status: accepted
- Date: 2026-12-10
- Implements: ticket #675 (E02 Tally, Expodite parity); builds on ADR 0115-0118
- Migration: 0748

## Context

The names export (`masters.export`) already tells us which ledgers, groups, voucher types and
stock items exist in the customer's Tally. Nothing used it to follow changes made *in* Tally: a
renamed party ledger broke every later voucher (Tally rejects an unknown ledger name), a ledger an
accountant created by hand stayed unknown to us, and products had no link to stock items at all.

## Decisions

1. **GUID when we have it, name otherwise.** `MasterName` gains an optional `guid` (≤ 64): bridges
   from #676 send Tally's GUID, older ones don't, and both are accepted. `tally_masters.guid` keeps
   it; `tally_party_ledgers.tally_guid` and `tally_stock_item_links.tally_guid` learn it the first
   time a linked name appears in an export with a GUID. A GUID reported for two names in one export
   is treated as no GUID for both (logged).
2. **Renames** (ledgers and stock items): a link with a GUID that the export now shows under
   another name takes the new name; a `settings.party_ledgers` override that held the old name
   follows, and the mapping's version is raised so a stale form is refused. Audit `update` on the
   party (product) and event `tally.ledger_renamed` / `tally.stock_item_renamed`. A link is never
   re-pointed by name alone.
3. **Missing.** A link whose name and GUID are both absent from a *non-empty* export of its kind
   opens one `missing` review row (never a second while one exists).
4. **New names.** A ledger under the mapping's customer group (role `customer`) or supplier group
   (`supplier`; `settings.supplier_group` when #654 adds it, else "Sundry Creditors") that no link
   or override uses is matched to live parties without a link whose normalised `legal_name` or
   `display_name` equals the normalised ledger name; stock items to live products by `name` or
   `sku`. Exactly one candidate that no other new name also claims: linked (`created_by_sync =
   false`, `matched_by = auto`), audit + `tally.ledger_matched` / `tally.stock_item_matched`.
   Several: an `ambiguous` review row listing the candidates; neither is linked. None: nothing.
   A party with a person's override counts as linked.
5. **Normalisation:** NFKC, `casefold`, every run of `[\W_]+` one space, stripped. No legal-suffix
   stripping and no fuzzy matching: deterministic, and "Acme" never merges with "Acme Pvt Ltd".
6. **An empty list for a kind means "not exported".** That kind is skipped: no `missing` rows and
   no wipe of `tally_masters` for it. Non-empty lists replace the kind as before.
7. **Daily refresh.** `TallyBridgeService.lease` asks for a names export when sync is on and
   `masters_synced_at` is NULL or older than `MASTERS_REFRESH_HOURS` (24). An open export is reused.
8. **Review list.** `tally_master_reviews` (kind `ledger`/`stock_item`, reason `ambiguous`/
   `missing`, status `open`/`linked`/`ignored`); at most one open row per kind, reason and name; a
   closed row never reopens for the same name. `GET /integrations/tally/reviews` (`finance:read`),
   `POST …/reviews/{id}/resolve` (`finance:write`): `link` with `party_id` (ambiguous ledger),
   `product_id` (ambiguous stock item) or `tally_name` (missing: must be in the latest export; the
   link is re-pointed), or `ignore`. Audit `update` on `tally_settings` + `tally.review_resolved`.

## Where the code sits

`app/services/tally/readback.py`: pure helpers (`normalise`, `clean_export`, `plan_links`,
`party_candidates`, `product_candidates`, `decide`) with no database, then `apply_masters`, which
reads and writes through repositories and *returns* the changes it made. The engine has no audit
or event repositories, so `TallyBridgeService.report` writes their audit rows and events (the
bridge identity is a SYSTEM actor).

## Consequences

- Matching runs inside the bridge's report request; parties and products are not entity-scoped.
- Each export reads all live parties (or products) once, and only when it holds a new name under a
  party group (or any new stock item).
- Both new tables are tenant data under forced RLS.
- `tally.review_opened` (audit `create` on `tally_master_review`) is written when a review row is
  opened.
