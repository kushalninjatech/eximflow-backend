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
