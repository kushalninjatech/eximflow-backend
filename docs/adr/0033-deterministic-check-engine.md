# 0033 · Deterministic cross-document check engine and discrepancy lifecycle

- Status: accepted
- Date: 2026-12-01
- Relates to: BUILD_PROMPT §8.6, §9.2, §16 M6; ADR 0010 (validators)

## Decision

1. **Input** is a field matrix `{field_key: {source: value}}`; a source is `MASTER`, `BOOKING`,
   `LC`, `PRESENTATION` or a document type code, optionally `#n` for a second document of a type.
   Values may carry `document_id` and `evidence_ref`. The CheckGraph will build this matrix from
   extracted fields and call the same service.
2. **Rules** (`check_rules`, starter set generalised from schema_v0 §12 in
   `app/rules/starter/check_rules.yaml`) list sources in reference order: the first source with a
   value is the reference, every other source is compared to it, and each mismatching source is its
   own finding with both values and a fix ("BL draft: HS code 5205.24 should be 5205.23 as per
   invoice."). Operators: `exact` (normalisers incl. `hs_code`, `un_number`, `hazard_class`,
   `container`, `date` from `app/validators`), `normalized_text` (case, accents, punctuation, legal
   forms: "CO., LTD." = "CO LTD" ≠ "CORP"), `fuzzy_text` (never above `warning`), `numeric_tolerance`
   (abs/pct), `as_set`, `date_order`, `presence`, `consistency` (gross ≥ net, equipment and
   container count vs booking) and `lc_term` (32B+39A, currency, 44C, 44E/44F, 48 + 31D, clean
   BL, 43P/43T, 45A, 20). LC date logic uses `app.validators.dates`.
3. **Missing values are never findings** except for `presence` rules; unreadable values are `info`.
   `as_of` is passed in, so the engine is pure and replayable; each run stores its inputs and hash.
4. **Discrepancies are per shipment, keyed by fingerprint** (rule, field, subject, values). A re-run
   keeps a person's accept/dismiss, reopens a fixed one that comes back, and marks open ones
   `fixed` only when the run evaluated that rule and included the subject document (a partial run
   never "fixes" what it didn't look at). Accept/dismiss require a person.
5. **Quality gate**: the synthetic golden set (`tests/rules/golden.py`, 6 industries × 3 seeds ×
   LC/no-LC, 20 injection kinds and clean controls with benign variations) must keep 100% recall on
   blocking injected discrepancies and < 5% false positives (currently 0%).
