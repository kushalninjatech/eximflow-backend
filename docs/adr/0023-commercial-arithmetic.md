# 0023 · Commercial arithmetic: exact decimals, one rounding per printed amount, Incoterm charges

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.3, §16 M8 ("quotation arithmetic exact"), CLAUDE.md hard rule 8

## Context

Quotations, sales orders / proforma invoices and purchase orders carry money that a buyer, a bank (LC
presentation) and customs will re-add by hand. A total that differs by one cent from the sum of the
printed lines is a discrepancy. The brief asks for rounding to the currency's minor unit "only at the
final display/total step" and for totals that always equal the sum of their parts; those two goals
conflict if lines are displayed rounded but totals are rounded from unrounded sums.

## Decision

`app/services/pricing.py` is pure (no I/O), `Decimal` only (floats raise `TypeError` at construction),
80-digit working precision, and test-first (`tests/services/test_pricing.py`, ~770 cases).

1. **Unit prices are never rounded** to the minor unit; they keep the 4 stored decimals.
2. **Every printed amount is rounded exactly once, from its exact value**, half up (commercial
   rounding, what buyers and accounting packages reproduce): line gross (qty × price), line discount,
   header discount, insurance. Nothing rounded is ever re-rounded.
3. **Totals are exact sums of printed amounts**: line net = gross − discount; subtotal = Σ line net;
   goods = subtotal − header discount; total = goods + freight + insurance. `exact_total` and
   `rounding_difference` expose the drift from unrounded arithmetic (bounded by half a minor unit per
   printed part; property-tested).
4. **Minor units** come from the shared ISO 4217 table in `app/validators/iso.py` (identical to the
   reference seed's `currencies.csv`), so pricing works before a cell is seeded and never needs a DB
   call. JPY 0, USD 2, KWD 3, CLF 4. Codes without a minor unit (XAU, XDR, XXX) are refused; request
   schemas use `validate_currency(tradable=True)`.
   Given amounts (freight, insurance, fixed discounts, fixed advances) must already fit the minor unit.
5. **Incoterm charges** (freight, insurance), derived from the shared Incoterms 2020 table
   (`app/validators/incoterms.py`: `seller_pays_main_carriage`, `seller_insures`):
   - EXW, FCA, FAS, FOB: neither (a non-zero value is a 422).
   - CFR, CPT: freight required (> 0), insurance forbidden (the buyer insures).
   - CIF, CIP: freight and insurance required.
   - DAP, DPU, DDP: freight required, insurance optional (shown if the seller lists it).
   - No Incoterm (domestic purchase orders): both optional.
   A missing required value makes a draft *incomplete* (stored with empty totals and a
   `pricing_missing` list); an inconsistent value is a 422 with a stable `code`.
6. **Insurance from a rate** is the premium on `cover`% (default 110%, configurable 100–200) of the
   CIF value, which contains the premium itself: `I = r·k·(G + F) / (1 − r·k)`, G = goods after
   discounts. Either an amount or a rate, never both.
7. **One currency per document.** Lines carry no currency; an optional line `currency` must equal the
   header's. Supplier costs are entered in the document currency. FX conversion (with stored rate and
   date, BUILD_PROMPT §4) is deferred; purchase orders raised from a sales order use its currency.
8. **Margin** = goods value − Σ round(qty × unit cost), only when every line has a cost; freight and
   insurance are pass-through. Margin % is rounded to 0.01.
9. **Totals are stored** (`subtotal_amount`, `total_amount`, `margin_amount`, …) by recomputing from
   inputs on every write, so boards sum values in SQL. A CHECK ties `pricing_status='complete'` to a
   non-null total.
10. **Advance on a PI**: a percentage of the total (rounded once) or a fixed amount ≤ total.

## Consequences

- PI/CI generators (M3) print stored line and header amounts verbatim; they never re-add.
- Multi-currency costing (buy in INR, sell in USD) needs an FX ADR before margins can mix currencies.
