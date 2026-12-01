# 0112 · Open-balance import kinds: grouped rows, references, numbers, permissions, marking

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0106 (validate → fix → idempotent confirm; templates from the kind schema), 0107
  (exact party links), 0037 (imports), 0080 (AI mapping switch), 0074 (archive)
- Screens: IMX-02, ONB-04 (CORE_PRODUCT_CHECKLIST §3 U10, §4.17)

## Context

A company that starts on EximFlow has a book in flight: price lists, confirmed orders partly
shipped, containers at sea, invoices not yet paid, export proceeds not yet realised, letters of
credit partly drawn. Typing that in by hand takes days and is where mistakes enter the money. The
wizard of ADR 0106 imports one record per row of master data; open balances are transactions with
lines, links to each other and states other modules own.

## Decision

1. **Six kinds** on the existing wizard endpoints (no new routes): `price_lists`, `open_orders`,
   `open_shipments`, `open_invoices`, `open_realisations`, `open_lcs`. Each declares its fields,
   example row, required fields and mapping requirements in `app/services/imports/kinds.py`, so the
   templates (XLSX/CSV/JSON), the mapper's synonyms and the row checks come from one spec, as for
   the master-data kinds. AI column mapping stays with parties and products (the reader's prompt
   v1); the new kinds map by their multilingual synonyms and by hand, which works with AI off.
2. **Grouped kinds.** Price lists, orders and shipments have lines: a row is a line and rows with
   the same list name / order number / shipment number (case and spacing ignored) form one record,
   in row order. The record's own columns are read from the group's first row; later rows may
   repeat them or leave them blank, and a different value is a `group_mismatch` error on that row
   naming the first row. **A group is all or nothing:** one invalid row marks every other row of its
   group `group_has_errors` (pointing at the rows to fix), so an order is never created short of a
   line; fixing a row re-validates the whole file. Confirm creates each complete group in one
   savepoint; a group the target service refuses makes all its rows `not_created`. A row added to
   a group that was already created is `group_already_imported` (add the line on the record).
3. **References resolve exactly, never fuzzily**, against the workspace — which includes records
   created by earlier imports, so the kinds are imported in dependency order (parties and products
   → price lists → orders → shipments → invoices → realisation entries → LCs). Buyers by tax ID,
   else exact name or short name, else legal name without legal forms (ADR 0107's rules, archived
   parties refused); products by SKU; orders by their number (also the PI number); shipments by
   number; invoices by number; payment terms by the catalogue name (else kept as the order's
   wording). No match, several matches or an archived target is a row error on the field that named
   it (`*_not_found`, `party_ambiguous`, `*_archived`).
4. **Numbers.** Orders, shipments and invoices keep the number they carry in the old system as
   their reference (people, buyers' remittances and bank advices quote them; an invoice number is a
   legal document number). A number that the workspace's own series could still issue
   (`INV/26-27/0042` while the invoice series' next value is 12, or any number of a later period)
   is refused with `number_in_series`: raise the series' next number in Settings → Numbering first,
   so a later invoice can never collide. Price lists get the next `PRL-` reference. LCs keep their
   LC number (its natural key).
5. **Values.** Dates are read day first (30/11/2026, 30-Nov-2026, ISO, Excel dates); a numeric date
   that can only be month-first is refused, never swapped. A point is the decimal mark; commas,
   spaces and apostrophes group thousands; with both marks the last is the decimal mark; a lone
   comma before exactly three digits ("12,500") is refused as ambiguous. Money fits its currency's
   minor unit. Quantities carry the product's unit unless a unit is given, and it must convert.
6. **Duplicates** (reported, never merged): a live price list with the same name; an order,
   shipment or invoice with the same number; an LC with the same number; a realisation entry of the
   same invoice with the same declaration, amount and date. Within a file the second row of a flat
   kind with the same identity is a duplicate of the first.
7. **Marking.** Every record an open-balance import creates gets a row in `imported_records`
   (import, kind, subject type and id, the spreadsheet rows) and an audit entry on the record
   itself, "Imported as an opening balance from <file>" with `source: import` and the import id,
   so the record's history (W-06) says where it came from. Modules create their records through
   their own services first (numbering where they number, validation, audit, events, track
   signals), then the import marks them.
8. **Permissions per kind.** The wizard's routes need any of `master:write`, `trade:write` or
   `finance:write`; each import then needs its kind's permission, the one creating the record by
   hand needs: master data and price lists `master:write`; orders, shipments and LCs
   `trade:write`; invoices and realisation entries `finance:write`. A list of imports shows only the
   kinds the caller may import; reading or changing another kind's import is 403.

## Consequences

- Imports stay in the request transaction (ADR 0037 §5); a 5,000-row file of grouped kinds is
  re-validated on each row fix, which is in-memory work over one read of the references.
- The kinds that depend on others fail loudly when imported out of order (unresolved references),
  and the person fixes the reference in the row or imports the missing file first.
- Opening records never send anything: no PI is drafted, no reminder or approval is proposed by the
  import itself; collection timers start for open invoices as for any issued invoice.
