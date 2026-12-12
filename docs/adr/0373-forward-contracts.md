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

## Amendment (#240): utilise, roll over, undo, and realised FX

10. **Utilise** (`POST /fx-contracts/{id}/utilise {amount, spot_rate, utilised_on?, payment_id?,
    reference?}`, `If-Match`) on `booked`, `partly_utilised` or `rolled_over`: amount at most the
    balance (422 `exceeds_forward_balance`); gain or loss = (contract rate − spot) × amount in the
    quote currency, rounded once (ADR 0023), positive a gain; `utilised_amount` and
    `balance_amount` move by the amount and the status becomes `partly_utilised` or, at a zero
    balance, `utilised` (a further write is 409 `fx_contract_closed`). With `payment_id` the
    receipt must exist in the workspace (404), be in the contract's `base` currency (422
    `payment_currency_mismatch`), and the utilisations linked to it may not exceed its amount (422
    `exceeds_payment`; the receipt row is locked while checking).
11. **Roll over** (`POST /fx-contracts/{id}/rollover {to_maturity, to_rate, rolled_on?}`,
    `If-Match`) on `booked`, `partly_utilised`, `rolled_over` or `expired` with a balance:
    `to_maturity` after the current maturity (422 `rollover_date`); a rollover row records
    from/to maturity and rate and the balance; the contract takes the new maturity and rate and
    becomes `rolled_over` (still usable and cancellable). The maturity timer keeps its dedupe
    key: a pending one moves to the new date with the new payload, a fired one (the contract had
    expired) is re-armed, and the handler ignores any wake-up whose date no longer matches the
    contract's. The handler now also expires a `rolled_over` contract.
12. **Undo** (`DELETE /fx-contracts/{id}/utilisations/{uid}?reason=`, `If-Match`) on a
    `booked`-to-`utilised` or `expired` contract (not `cancelled`; the ticket does not forbid
    `expired`, and mistakes happen) deletes the utilisation row and restores balance, utilised
    amount and total gain or loss; the status is the one the remaining history gives (last
    rollover: `rolled_over`; last utilisation: `partly_utilised` or `utilised`; none: `booked`),
    which is what it was before that utilisation when it was the latest; an `expired` contract
    stays `expired`. After a rollover the balance returns under the new rate and maturity (the
    contract is not moved back). The reason goes in the audit entry. Record only: no approval, no
    outbox.
13. **Events** `fx_contract.utilised`, `.rolled_over`, `.utilisation_undone`: reference, status
    and the utilisation id, never amounts.
14. **Realised FX (ADR 0123)** keeps measuring receipts against the invoices' booked rates; the
    forward gain or loss is a **separate** figure and never changes those numbers.
    `GET /payments/realised-fx` gains `forward_gain_loss` on each group and on the report.
    **Groups** are allocation-based: the summed gain or loss of utilisations linked to the
    receipts of that group, counting only contracts quoted in the workspace's base currency
    (amounts of different currencies are never added). A receipt's figure is spread over ALL its
    live allocations pro rata to the amounts they cover, rounded to 4 places (the remainder on the
    last line when the report shows every allocation), so a report filtered to one customer shows
    only that customer's share. The **report total** is every forward gain or loss in the period,
    independent of allocations and filters: utilisations on receipts by the receipt's value date,
    and utilisations without a receipt by `utilised_on`; groups need not add up to it.
    `GET /payments/{id}` gains `forward_utilisations` (`fx_contract_id`, `ref`, `amount`,
    `rate` = the spot rate recorded, `gain_loss`, `quote` = the contract's quote currency, #916).
15. **Expiry after a rollover**: the maturity task is keyed `fx_contract:<id>:maturity`; when that
    task was finished and the contract expires again, the new task is keyed with the maturity
    date appended, so finance always has an open task for the latest maturity.

## Consequences

- `utilised_amount + balance_amount` always equals `amount`; a rollover re-schedules the maturity
  timer with the same dedupe key.
- Forward gains and losses sit beside realised FX (ADR 0123), not inside it.
- Contracts are not tied to a legal entity yet (ADR 0130); add `entity_id` when finance per entity
  needs it.
