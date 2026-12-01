# C0 · Import wizard: price lists and open balances

Screens: IMX-02 (types: price lists, open orders, open shipments, open invoices, open realisation
entries, open LCs), ONB-04 (opens it). API_PLAN §14 import rows (no new routes: the existing wizard
endpoints take the new kinds). Checklist §3 U10, §4.17 ("Import open balances"), §6 (a new tenant
starts with its open book). Decisions: ADR 0112 (open-balance kinds: grouped rows, references,
numbers, permissions, marking), ADR 0113 (a shipment's opening balance through the coordinator),
ADR 0114 (opening amounts in orders, invoices, realisation and LCs). Builds on ADR 0106/0107
(validate → fix → idempotent confirm; templates from the kind schema), 0080 (AI mapping switch).
Migration `0059` (down `0057`).

## Kinds

| kind | a row is | record created through | links by | dedupe |
|---|---|---|---|---|
| `price_lists` | a line (lists grouped by name) | `PriceListService` create → lines → activate | SKU; buyer by tax ID / name | live list with the same name |
| `open_orders` | a line (orders grouped by order number) | `SalesOrderService.open_balance` | buyer, SKU, payment term (catalogue name, else wording) | order number (ref) |
| `open_shipments` | a cargo line or header only (grouped by shipment number) | `ShipmentCoordinator.create` + `OpeningBalanceRecorded` + containers + BL | buyer, order number, SKU (→ the order's line) | shipment number (ref) |
| `open_invoices` | an invoice | `ReceivablesService.open_balance` (+ FX rate via `PaymentService.create_rate`) | buyer, order number, shipment number | invoice number |
| `open_realisations` | a realisation entry | `RealisationService.open_balance` | invoice number, shipping bill (customs declaration when one matches) | same invoice + shipping bill + amount + date |
| `open_lcs` | an LC | `LetterOfCreditService.create(…, opening=)` + lifecycle transitions | order number, shipment number | LC number |

Grouped kinds: the first row of a group carries the header (later rows may repeat it or leave it
blank; a different value is `group_mismatch`); one invalid row holds back its whole group
(`group_has_errors` on the others) so an order is never created without a line; a group is created
in one savepoint. References resolve exactly (case-insensitive numbers; parties by tax ID, then name
— ADR 0107 rules) against the workspace, which includes earlier imports; no match is a row error.

## Data (migration 0059)

- `imports.kind` CHECK extended with the six kinds (live constraint; downgrade removes only them).
- `imported_records` (tenant RLS): import, kind, subject type/id (unique), row numbers — every
  record an import created; plus an audit entry "Imported as an opening balance" on the record.
- `shipment_track_changes.source` gains `opening_balance` (live constraint).
- `sales_order_lines.opening_shipped_qty` (shipped before the import; fulfilment counts it).
- `letters_of_credit.opening_drawn_amount`, `opening_settled_amount` (utilisation counts them).
- `realisation_records.payment_id` / `allocation_id` nullable together (an opening entry realised
  before EximFlow has no payment record).

## Tests

- Unit: parsers (dates day-first, money to the minor unit, breaks, containers, states), kind specs
  ↔ copy ↔ mapper ↔ templates for all kinds, row checks per kind, grouping (mismatch, held back,
  in-file duplicates), numbering-collision guard, shipment opening-balance rules (pure), track
  conflicts, importer logic with fakes, endpoint permissions per kind.
- Integration (Docker): each kind over HTTP (validate → fix → confirm → re-confirm creates
  nothing), dedupe against existing records, unresolved references, permission denials per kind
  (finance can import invoices but not orders; sales the reverse), tenant isolation, the
  coordinator's opening proposal (history source, refused on a used shipment), migration 0059.
- Acceptance `tests/integration/imports/test_open_balances_acceptance.py` (AI off): new tenant →
  templates → parties/products → price lists → open orders → open shipments → open invoices → open
  realisations → open LCs, some invalid rows fixed in place → ageing, order fulfilment balances,
  shipment phases, realisation due list and LC utilisation show the imported book; re-confirming
  every import creates nothing.

## Built (evidence)

- Kinds on the existing endpoints (`x-screens: IMX-02`): templates (`GET /imports/templates/{kind}`
  for the six kinds), upload, map, fix rows, confirm. API_PLAN §14 import row: `main`.
- Code: `app/services/imports/opening/` (`reader`, `refs`, `loading`, `grouped`, one importer per
  kind, `kit` with the marker), `app/services/imports/parsing.py`, `app/core/numbering.could_issue`;
  module entry points `SalesOrderService.open_balance`, `ShipmentCoordinator.create(ref=)` +
  `OpeningBalanceRecorded` (`tracks.opening_moves`/`opening_conflicts`),
  `ReceivablesService.open_balance`, `RealisationService.open_balance`,
  `LetterOfCreditService.create(opening=)`.
- Tests: unit `tests/services/imports/test_opening_*.py`, `test_parsing.py`, `test_permissions.py`,
  `tests/services/shipments/test_tracks_opening.py`, `tests/core/test_numbering_collisions.py`;
  integration `tests/integration/imports/test_open_balances.py`, `test_opening_modules.py`,
  `test_opening_refusals.py`, `test_migration_0059.py`, acceptance
  `test_open_balances_acceptance.py`.
- Not built: licence balances (P1 licences module); AI column mapping for the new kinds (the
  reader's prompt v1 covers parties and products; the new kinds map by synonyms and by hand).
