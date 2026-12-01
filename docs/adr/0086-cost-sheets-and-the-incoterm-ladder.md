# 0086 · Cost sheets and the Incoterms 2020 price ladder

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0023 (commercial arithmetic), 0025 (cost visibility), 0045 (incentives via packs)
- Screens: QUO-03; API_PLAN §5 (`GET/PUT /orders/quotations/{id}/cost-sheet`, `POST /costing/calculate`)

## Context

An exporter prices from cost: the goods and packing, then whatever each Incoterm makes the seller
pay on the way to the buyer (inland haulage, export clearance, terminal handling, main freight,
insurance, destination charges, import duties), plus price-based costs (agent's commission,
finance on the credit period, bank charges) and a margin. QUO-03 shows that build-up for every
term at once and can run backwards from a buyer's target price. Export incentives (India's RoDTEP,
duty drawback) are part of the decision but are pack data, never constants in the core.

## Decision

1. **Pure engine** `app/services/costing.py` (no I/O, `Decimal` only, floats refused, 80-digit
   working precision), test-first (`tests/services/test_costing.py`, ~250 cases incl. property
   tests). `POST /costing/calculate` is the stateless endpoint; a quotation's stored sheet is
   `quotation_cost_sheets` (one per quotation, inputs as validated JSON, the computed ladder as a
   snapshot, `version` for `If-Match`).
2. **Stages, not a cumulative list.** Each cost element has a stage (origin, export, loading,
   carriage, insurance, destination, unloading, import, price) and each term covers a set of
   stages (`app/core/sales_constants.TERM_STAGES`), following the seller's obligations of
   Incoterms® 2020 (costs at A9/B9 of each rule):
   - EXW: goods and packing only (the buyer clears export and loads);
   - FCA, FAS: + export clearance and pre-carriage to the named place / alongside the ship
     (FCA at the seller's premises carries no pre-carriage: leave it out of the sheet);
   - FOB: + origin terminal handling and loading on board;
   - CFR / CPT: + main carriage; CIF / CIP: + insurance;
   - DAP: + destination terminal and delivery to the named place, ready for unloading;
   - DPU: + unloading at destination; DDP: DAP + import clearance, duties and taxes (not unloading).
   D terms carry the seller's insurance when the sheet has one (the seller bears the risk to
   destination; ADR 0023 §5 treats it as optional). CPT/CIP cover the same stages as CFR/CIF for
   any mode. `other` costs name their stage.
3. **Price-based shares solve exactly.** With C the fixed cost of a line at a term, m the margin
   (share of the price) and p the sum of percentage elements the term covers:
   `P = C / (1 − m − p)`. Insurance is `rate × cover` of the price (default cover 110%), because
   the insured value contains the premium (as ADR 0023 §6). The reverse calculation solves
   `m = 1 − p − C / P_target` at the target term and prices the other terms with that margin, so
   the target prints exactly. `1 − m − p ≤ 0` is refused (`percentages_too_high`).
4. **Allocation.** Per-unit amounts follow each line's quantity (per-unit without a line needs
   one unit across lines); per-lot amounts follow each line's goods-and-packing value (equally
   when that is zero), or go to the line they name.
5. **FX.** Costs may be in any currency; rates are `1 base = rate quote` (the FX screen's form).
   A rate missing from the request is the workspace's newest recorded rate within 30 days
   (`fx_rates`, read only — money-india owns FX edits), reported with its date and source; no
   rate is a 422 `fx_rate_missing`, never a guess.
6. **Incentives are pack data and income, not a discount.** A programme must be an export
   incentive of the workspace's country pack (`CountryPack.incentive_programs`, ADR 0045); the
   rate is what the person enters (no rate tables yet: products-pricing owns HS rate data). The
   amount is `rate × FOB value` (rounded once) and is shown beside the margin
   (`margin_with_incentives`) for every term except EXW; it never lowers the price. This keeps
   the ladder linear and avoids promising a price that depends on a government credit.
7. **Rounding (ADR 0023).** Unit prices keep 4 decimals; line totals, each component total and
   each incentive are rounded once to the minor unit; the margin is the price total less the
   printed components, so every column adds up (property-tested).
8. **Apply to a draft quotation** (`apply_to_quotation: true`): each line's goods price and cost
   per unit at the quotation's Incoterm (4 decimals); freight and insurance become the
   quotation's own charges when its Incoterm carries them (C and D terms), so its total equals
   the sheet's up to rounding. Costs set this way are `cost_source = manual`, ref "Cost sheet".
   A margin approval no longer covering the new margin is cleared (ADR 0087).
9. **Visibility.** Sheets and the calculator are cost data: `trade:write` or `finance:read`
   (ADR 0025); events carry no amounts.

Verified 2026-12-01 against ICC's Incoterms® 2020 pages (iccwbo.org: costs at A9/B9; CIF default
cover Institute Cargo Clauses (C), CIP Clauses (A); DPU seller unloads) and the Expeditors
Incoterms® 2020 reference chart (who pays which cost per rule). The 110% minimum cover comes from
the rule text as summarised by Trade Finance Global and Pillsbury (the ICC text itself is sold,
not public); it is the default and stays editable (100–200%).

## Consequences

- A cost sheet references quotation lines by id; an edit that replaces the lines keeps the sheet
  readable by line number, and the next save re-costs it.
- HS-based incentive rates can plug in later as pack data without changing the engine.
