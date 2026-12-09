# 0720 · Customs checklist check and shipping-bill reading

- Status: accepted
- Date: 2026-12-09
- Extends: ADR 0031 (canonical fields), ADR 0048 (no auto-accept without calibrated thresholds),
  ADR 0212 (shadow mode), ADR 0006 (reference tables, no Postgres enums)
- Screens: DOC-05 (document review), CUS-03 (checklist), CUS-04 (declaration) · Ticket: #701
  (epic E05); #647, #648, #702, #703 cite this ADR

## Context

Expodite reads the broker's checklist and the filed shipping bill; V1 must match it (owner,
2026-12-09). Four tickets build on one shared contract: what Document reading reads from those two
documents. This ADR fixes the contract and the shape of the four features; #701 delivers the
reading, the rest follow.

## Decision

1. **Reading goes through the existing job and gate.** No new AI task, prompt or router entry.
   `CUSTOMS_CHECKLIST` (migration 0054) and `EXPORT_DECL` (0065) keep their types; migration
   0731 gives both one `expected_fields` list. Reading stays in suggest mode: nothing is accepted
   without a tenant's calibrated threshold, and a person confirms or types each field on DOC-05
   (the manual twin works with AI off). The `document_reading` accuracy gate (extraction suite,
   real-model nightly #63) measures the new keys over the widened golden set.
2. **Generic keys.** `shipper.customs_id`, `shipper.tax_id`, `shipper.bank_code`,
   `customs.value`, `customs.value_local`, `customs.exchange_rate`, `customs.export_tax_basis`,
   `customs.export_tax_amount`, `customs.duty_remission_claimed`,
   `customs.exporter_declaration` and per item `line.scheme_code`,
   `line.duty_remission_amount`, `line.drawback_amount`, `line.drawback_serial_no`. India's names
   (IEC, GSTIN, AD code, RoDTEP) appear only in labels; country meaning lives in packs and in the
   tickets below. #200 reuses these keys instead of adding parallel types.
3. **Checklist comparison (#647).** The broker's checklist is compared with our own data, field
   by field. Results: `match`, `blocking`, `check`, `not_read`, `no_reference`. Findings are kept
   per checklist version, with rounds, and approving the checklist is guarded while a blocking
   finding is open.
4. **Correction note (#702).** A blocking finding drafts a note to the broker through Approvals;
   nothing is sent without a person approving it.
5. **Shipping-bill proposal (#648).** The reading of the filed bill proposes a declaration
   record, suggest only. The person records it through the normal declaration routes, which
   validate as today.
6. **Claimed amounts (#703).** The pack's shipping-bill items carry `rodtep_amount` and
   `drawback_amount` (INR); #703 moves the claimed amounts onto incentive claims.
7. **Golden set.** The synthetic set gains `CUSTOMS_CHECKLIST` and `EXPORT_DECL` for India-origin
   shipments only (fictitious names, valid-format IEC, GSTIN with check character, AD code).
   This changes the set the nightly measures, so `coverage_drop_points` compares the next
   nightly with a record made on a smaller set: expect one step in coverage, not a regression.

## Hazards

- **Untrusted files.** Checklists and shipping bills come from outside the company. Their text
  reaches models only inside the reader's untrusted data blocks and never selects a node,
  recipient or status.
- **No auto-accept** without thresholds: a new key has no threshold row, so it reads "needs
  review" until calibrated.
- **Nothing is filed with customs.** We read, compare, draft and record; the broker files.
- Indian digit grouping (`10,34,780.00`) is parsed by the money normalizer; a value without a
  decimal part and with several commas is refused and left for the person.

## Consequences

- Reversible: downgrade restores both lists and removes each new key no `document_fields` row
  uses; a used key stays.
- Reference data only: no tenant table, no route, no OpenAPI change.
