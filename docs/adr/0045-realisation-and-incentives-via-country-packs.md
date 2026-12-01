# 0045 · Realisation and incentives through country packs

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0003 (country packs), 0012 (pack framework); BUILD_PROMPT §1.2, §8.10; hard rule 9

## Decision

1. **Pack framework, extended minimally** (`app/packs/base.py`, existing packs unchanged):
   - `CountryPack.realisation: RealisationScheme | None` — ordered `RealisationStage`s (code, name,
     who records it, reference label, `drafts_filing`), optional `filing_name` + pure
     `filing_draft` builder, `deadline_months`, trade directions. The first stage is always recorded
     by the system when a payment is matched.
   - `IncentiveProgram.rules: tuple[IncentiveRule, ...]` and `declaration_fields` — pure rules over
     `IncentiveFacts` (declaration ref/date, pack-defined declaration facts, our invoice) returning a
     `Blocker(code, message, action, correction)`. Reusable rules live in `app/packs/incentives.py`.
   Packs stay pure (import-linter): no DB, no services.
2. **The tenant's own country decides** (the exporter's jurisdiction): realisation records are
   created per allocation when the tenant's pack has a scheme for the invoice's trade direction;
   incentive claims are refused (422) when the pack has no programmes. `_global` and most packs
   declare no realisation; their incentive programmes have no rules yet (no blockers).
3. **IN pack**: stages payment received → FIRA / bank advice → e-BRC filed → e-BRC issued; e-BRC
   data is drafted when the bank advice is recorded; 9-month realisation deadline
   (TODO(verify): RBI has varied this period). Blockers: shipping bill missing (all programmes);
   RoDTEP declaration missing; drawback scheme not declared; invoice value on the shipping bill ≠
   our invoice (currency or more than 1 unit) — these three ask the broker to amend; IGST refund
   waits for the EGM (nothing to draft).
4. **Never filed.** e-BRC data is stored on the record for a person (or the bank) to submit; the
   "filed" and "issued" steps are recorded by a person with the reference. No `government_filing`
   approval is proposed (approving it would only create an outbox item no adapter may send);
   tests assert none exists. Declaration problems become `request_amendment` messages to the
   claim's customs broker (party role `customs_broker`, contact from master data) through
   `ApprovalService.propose`, deduped on the blocker set.
5. **Claims**: one per shipment and programme; status `eligible`/`blocked` follows the blockers on
   every write until a person moves it to claimed/sanctioned/received/rejected/expired; a blocked
   claim can't be marked claimed. "Incentives due" = expected − received on open claims, per
   currency.

## Consequences

- Customs declarations aren't a core table yet; the claim carries the declaration reference and
  the pack-defined facts. When `customs_declarations` lands, claims link to it and read the facts.
- Adding a country's programme rules is a pack change plus tests; no core change.
