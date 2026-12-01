# 0061 · Learning from feedback: repeated corrections propose memories and rules

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §11.3, §16 M11 ("three similar corrections produce one proposed memory with
  evidence")

## Decision

1. **Deterministic, no model.** Signals are what people changed:
   - approval edits: `feedback` rows of kind `edit` with the structured word-level diff (ADR 0026); each
     changed word run becomes a correction keyed by party, action type and field;
   - document field corrections (`field_corrections` of kind `correct`), keyed by the shipment's
     customer, document type and field, on the value people wanted.
2. **Clustering.** Corrections group on (party, action, field, normalised before → after) for text
   edits and (party, action, field, normalised value) for field values. A group seen in at least 3
   distinct corrections proposes one memory item (`source=learning`, kind `preference`) with every
   correction as provenance, e.g. "Busan Textile wants Shah & Co. CHA as notify party — from 3 of your
   corrections". The proposal's `dedupe_key` is a hash of the pattern, so the nightly job never
   proposes the same pattern twice.
3. **Discrepancy fixes.** Discrepancies with status `fixed` grouped by destination country, rule, field
   and document type, across ≥ 3 distinct shipments, propose one `rule_suggestions` row
   (`source=feedback`, a conditional requirement for that document and destination, the discrepancies
   as evidence), deduplicated by its deterministic rule key.
4. Everything learned is a proposal: nothing is used until a person confirms or accepts it.
5. Lookback is 180 days; at most 5,000 rows per signal per run.
