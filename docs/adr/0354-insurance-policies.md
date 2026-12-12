# 0354 · Insurance policies: kinds, computed status and terms blocks

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0023 (money at the currency's minor unit), 0074 (archive, not delete), 0081
  (`/insurance-policies`)
- Screens: INS-01 · Build Map: BM-88 (BM-157 builds on it)

## Context

Exporters insure cargo under a marine open cover (each shipment is declared against it) or a
single-voyage policy, and many hold a credit-insurance policy with a limit per buyer. The
declarations ticket and credit checks (E09) need the policy and its terms as a source of truth.

## Decision

1. **One table, three kinds.** `insurance_policies.kind` is `marine_open | marine_single | credit`.
   The terms are typed JSON validated by Pydantic: `marine` for the two marine kinds, `credit` for
   credit; exactly the block that matches the kind is present (422 `policy_terms_mismatch`). The
   kind never changes. Credit buyer limits are rows of `insurance_buyer_limits` (E09 looks them up
   per buyer), one per buyer per policy; the credit block in the policy holds the other credit
   terms only.
2. **The status is computed, never stored**: `upcoming` (today before `valid_from`), `expired`
   (today after `valid_to`), `expiring` (30 days or fewer left, the last day included), else
   `active`; "today" is the workspace's time zone. The `status` list filter uses the same rules in
   SQL (a test walks every boundary day through both).
3. **Money** is `{amount, currency}` with the amount a string at the currency's minor unit;
   percentages are strings with four decimals. Every amount on a policy (terms, buyer limits) must
   be in the policy currency (422 `policy_currency_mismatch`) and fit its minor unit (422
   `amount_precision`). A buyer limit therefore carries the policy currency too; the column
   `limit_currency` is kept so a later ticket can allow another currency without a migration.
4. **The insurer** is a party with the `insurer` role, or free text in `insurer_name`; choosing a
   party fills the name when none is sent.
5. **Archive, not delete**: `DELETE` sets `archived_at` (If-Match); the live policy number is
   unique per workspace (409 `policy_no_taken`, also when restoring over a taken number);
   `POST .../restore` is for owners and admins (`finance:read` + `records:archived`); it is a
   deliberate exception to "writes need `finance:write`", because an admin can't edit the terms but
   can bring back an archived policy (no terms change; version, audit and event are written). The declarations ticket adds
   409 `policy_in_use` to the archive.
6. **Permissions**: `finance:read` to read, `finance:write` to write (commercial terms);
   `include_archived` needs `records:archived`. Events (`insurance_policy.created|updated|archived`,
   and `.restored`) carry the policy number, kind and status, never amounts; audit entries carry
   the terms.
7. **Usage** (`declared_total`, `declarations_count`, `open_claims_count`) is read through
   `InsurancePolicyRepository.usage`, which returns zeros until the declarations ticket fills the
   first two from its table and E09 the open claims.
8. **Buyer limits are keyed by `party_id`** on create and update. The update body may carry the read
   shape back (`id`, `party_name`, `country` are accepted and ignored). A PATCH `credit` block that
   omits `buyer_limits` keeps the stored limits; `"buyer_limits": []` clears them.

## Consequences

Buyer limits arrive `pending` unless the request says otherwise, so an unconfirmed limit never
counts as cover. Replacing a credit block keeps the row (and id) of a buyer that stays on it.

## Declarations (#252)

1. **One declaration per shipment under a marine policy** (`insurance_declarations`, migration
   0435, forced RLS, entity-scoped through the shipment: ADR 0130). A shipment has at most one live
   declaration (neither cancelled nor archived): 409 `declaration_exists`. The partial unique index
   also excludes archived rows, so an archived draft doesn't block a new declaration.
2. **Values are computed on the server**, in the policy currency, each rounded once to its minor
   unit (ADR 0023): `cif = invoice (+ freight for EXW, FCA, FAS, FOB)`;
   `insured = cif x (1 + uplift/100)`; `premium = max(insured x rate/100, min premium)`. A freight
   sent under another term is stored but not added (the price already includes it). The uplift
   defaults to the policy's; the rate and minimum come from the policy. Invoice or freight in
   another currency: 422 `declaration_currency_mismatch` (no FX guessing); EXW/FCA/FAS/FOB without
   freight: 422 `freight_required`.
3. **Policy checks** at create and on every draft change: the policy must be marine
   (409 `policy_not_marine`), valid on the sailing date (409 `policy_not_valid_on_date`), and list
   the mode (409 `mode_not_covered`). Declaring re-checks validity.
4. **Lifecycle** `draft -> declared -> certified`; draft or declared `-> cancelled` (reason, 5
   characters or more); certified and cancelled are final (409 `declaration_transition_invalid`).
   `declared` stamps `declared_at` and `declared_by` and freezes the figures; `certified` needs the
   insurer's number (422 `certificate_no_required`). Only a draft is edited or archived, or a
   cancelled one archived. Recording a declaration sends nothing to the insurer (hard rule 2).
5. **`late`** is computed on read: the declaration date (today for a draft) in the workspace's
   time zone is after the sailing date plus the policy's `declare_within_days`. Cancelled ones are
   never late.
6. **Usage**: `declared_total` and `declarations_count` on the policy add up declared and certified
   declarations whose sailing date is within the policy period, across every legal entity.
   Archiving a policy with a live declaration is 409 `policy_in_use`.
7. **Reference** from the existing `insurance_declaration` numbering series, which the `INS`
   document number also draws from (one counter for both).
8. **The `INS` document** prints the shipment's live declaration: policy number, insurer, clauses,
   certificate number once certified, CIF, uplift, insured value and premium. Without one it
   prints as before.
9. **Events** `insurance_declaration.created|updated|declared|certified|cancelled|archived` carry
   the reference and status, never amounts.

