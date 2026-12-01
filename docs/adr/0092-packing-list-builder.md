# 0092 · Packing-list builder: package rows, derived totals, consistency checks, PL through compose

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0052/0053 (compose, agreement, finalize through Approvals), 0090

## Context

SHP-11 builds the packing list package by package: ranges ("1-40"), marks, batches, pallets,
net/gross weight and dimensions per package, totals with an override, draft or final. The PL
document printed only cargo lines.

## Decision

1. `packing_lists` (one per shipment: status, shipping marks, notes, declared totals with a
   reason, revision count and reason, the finalized document) and `packing_list_packages` (range
   per cargo line and optional container; package type, marks, batch, pallet; quantity, net and
   gross weight per package with units; length/width/height with a length unit, or a volume per
   package). Package numbers never overlap (422); weights need a mass unit, dimensions all three
   and a length unit, never both dimensions and a volume.
2. **Totals are derived, never stored** (`app/services/shipments/packing.py`, pure): per row
   count × per-package values, converted exactly to kg and m³ and rounded once to 4 places;
   grand totals are `None` when any row lacks the value. Declared totals (with a reason) win on
   the document and are reported as a warning when they differ from the computed ones.
3. **Checks** returned on every read (`checks`, `can_finalize`):
   - blocking: no packages; a cargo line whose packages (when the line states them) differ from its
     rows, or with no rows; a line's net or gross weight different from its rows (to the gram, in
     any mass unit); per container and line, rows ≠ the container contents; rows without a
     container once containers are packed;
   - warnings: gaps in package numbers, a quantity that differs from the line (when units convert),
     declared totals.
4. `PUT /packing-list` replaces it (a shipment proposal). A final list needs `revision_reason` and
   goes back to draft. `POST …/packing-list/finalize` locks the shipment, refuses while a blocking
   check fails (409 `packing_list_inconsistent` with the checks), drafts the **PL document through
   compose** (the packages table, shipping marks and declared totals print; the agreement check
   still compares every shared field), then marks the list final with the document. The document
   waits for finalize in Approvals like every drafted document; re-finalizing after a revision
   makes a new version of the same PL (same number).
5. **Product packings** (products-pricing, ADR 0082): the read lists, per cargo line whose product
   has packings, how it packs in the default one (`suggestions`, from
   `ProductCatalogService.plan_packing`: packages, full packages and the last part, net/gross
   weight, volume, pallets). A package row may name `product_packing_id` (a live packing of its
   line's product, else 422): the package type, quantity, net/gross weight (gross = net + tare)
   and dimensions come from it wherever the row gives none; figures given on the row win, and
   the row keeps which packing it came from.
6. Removing a cargo line that is on the packing list is refused (409 `line_has_packages`);
   archiving a container its packages name is refused (ADR 0090).

## Consequences

- `POST /documents/generate {type: PL}` prints the packing list's packages too when one exists.
- Lines and contents stay the source of truth for shipped quantities: the packing list must agree
  with them to be final, it never rewrites them.
- Declared totals that differ from the cargo lines also show in the document check (the PL's
  weights against master data) for a person to accept before the PL can be finalized in
  Approvals.
