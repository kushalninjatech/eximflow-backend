# 0373 · Forward contracts: booked, cancelled and expired, recorded, never dealt

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0023 (rounding once to the minor unit), 0074 (archive, not delete), 0075
  (subjects), 0122 (a record-only finance resource), 0081 (`/fx-contracts`)
- Screens: FX-02 · Build Map: BM-142

## Context

Exporters sell their foreign-currency receivables forward to their bank to lock the rate. Finance
needs the open book of those contracts (bank, pair, amount, rate, booking and maturity dates), a
way to record a cancellation at the day's spot rate with the gain or loss on what was left, and a
nudge when a contract matures with a balance nobody used. EximFlow never deals with a bank (hard
rule 2): like payments out (ADR 0122), it records what finance did.

## Decision

1. **`fx_contracts`** (RLS, versioned, archivable): `ref` from the `fx_contract` series
   (`FWD/{fy}/{seq:4}`, taken at creation), bank name, optional bank party and the bank's deal
   number (`bank_ref`; the frontend's `ref` on create is that deal number), `base` (the currency
   sold forward: the receivable's) and `quote` (the currency bought), `amount` NUMERIC(18,4) in
   base, `rate` NUMERIC(18,6) quote per 1 base, `booked_on` (default today), `maturity_date`,
   `utilised_amount`, `balance_amount`, `status`, the cancellation (date, reason, spot rate),
   `gain_loss` NUMERIC(18,4) in the quote currency (positive = gain), notes.
   `fx_contract_utilisations` and `fx_contract_rollovers` (RLS, append-only rows) are created now
   so the contract's read carries them; the utilisation and rollover work writes them.
2. **Validation** (422): `maturity_date ≥ booked_on` (`fx_contract_dates`); `base ≠ quote`, both
   tradable ISO 4217 codes (`fx_contract_currencies`); `amount > 0` and `rate > 0` (request
   validation); the amount fits the base currency's minor unit (`amount_precision`); a bank party
   must be a live party of the workspace (`bank_party_not_found`).
3. **Statuses**: `booked` → (`partly_utilised` → `utilised`) | `rolled_over` | `cancelled` |
   `expired`; the CHECK lists all six. This decision sets `booked`, `cancelled` and `expired`.
4. **Cancel** (`POST /fx-contracts/{id}/cancel {reason, spot_rate, cancelled_on?}`, `If-Match`) on
   `booked` or `partly_utilised`: gain or loss on the balance = (forward rate − spot rate) ×
   balance, in the quote currency, rounded once half up to its minor unit (ADR 0023: INR 2, JPY 0,
   KWD 3). It is added to `gain_loss`; the balance stays as it was (the amount that was cancelled).
   The maturity timer is cancelled. Anything else is 409 `fx_contract_closed`.
5. **Edits** (`PATCH`, `If-Match`): only notes, `bank_ref` and `bank_party_id`, and not on a
   cancelled, utilised or expired contract (409 `fx_contract_closed`); any other field is a 422.
6. **Expiry**: creation schedules a timer (`fx_contract.maturity`, dedupe key
   `fx_contract:<id>:maturity`, payload the maturity date) due at 00:00 UTC the day after
   maturity. When it fires and the contract is still `booked`/`partly_utilised` with a balance,
   it becomes `expired` and finance gets one task on the contract ("Forward FWD/… matured with a
   balance: utilise, roll over or cancel"). Idempotent: a closed contract is left alone, the task
   carries the timer's dedupe key, and a timer whose maturity date no longer matches (a rollover
   moved it) or whose contract was archived does nothing.
7. **Archive** (`DELETE`, `If-Match`): only a `booked` contract with no utilisations (an entry made
   by mistake); otherwise 409 `fx_contract_in_use`. Lists hide archived contracts unless
   `include_archived=true` (workspace admins, ADR 0074).
8. **Who sees it**: forwards are finance data, not supplier costs. Reads need `finance:read`,
   writes `finance:write`; there is no partial view, so `amounts_visible` is always true. Events
   (`fx_contract.booked`, `.updated`, `.cancelled`, `.expired`, `.archived`) carry the reference
   and status, never amounts; audit entries carry them.
9. **A record like any other**: subject kind `fx_contract` (files such as the bank's deal
   confirmation, comments, tasks, history; finance permissions), searchable by reference and the
   bank's deal number.

## Consequences

- The utilisation ticket adds `/utilise` and `/rollover`, keeps `utilised_amount + balance_amount`
  equal to `amount`, and re-schedules the maturity timer with the same dedupe key on a rollover.
- Realised FX (ADR 0123) can add forward gains and losses once utilisations exist.
- Contracts are not tied to a legal entity yet (ADR 0130); add `entity_id` when finance per entity
  needs it.
