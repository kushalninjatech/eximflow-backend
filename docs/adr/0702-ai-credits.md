# 0702 · AI credits: one balance per workspace, debited with every metered AI event

- Status: Accepted
- Date: 2026-12-09
- Extends: ADR 0214 (AI meters), 0210 §9 and 0212 (shadow work is never billable), 0435 (billing
  data in the cell), 0006 (no enums, FORCE RLS)
- Ticket: #706 · Migration: `0704`

## Context

The owner decided (2026-12-09) that there is no paid billing at launch. Every workspace runs on
credits: AI usage spends one balance, every early-access workspace gets free credits, and at 0 the
owner tops it up for free. This keeps cost under control (about ₹30k a month at first) and shows
who uses what before prices are set. ADR 0214 already records every metered AI event, idempotently,
in the transaction that finishes the work. No billing provider, checkout, invoice or tax is part of
V1 (those tickets moved to V1.2). In this codebase "credit" already means trade credit limits
(ADR 0132), so everything here is named `ai_credit`.

## Decision

1. **Four tables** (migration 0704):
   - `ai_credit_rates`: global reference data, app role `SELECT` only. An effective-dated rate card:
     credits per meter unit, unique per `(meter, effective_from)`. Seeded from 2026-12-01 with
     `DEFAULT_RATES` (1 credit ≈ INR 1 of internal model + carrier cost). A new rate charges events
     from its `effective_from`; past debits never change.
   - `ai_credit_accounts`: tenant, FORCE RLS, one per workspace: `balance`, the grant cycle
     (`cycle_started_at`, `cycle_credited`) and the notice markers (`low_notified_at`,
     `exhausted_at`).
   - `ai_credit_entries`: tenant, FORCE RLS, **append-only** (app role `SELECT, INSERT`). Kinds
     `grant, top_up, usage, adjustment, expiry`; the balance is always the sum of the ledger.
     `source_key` is unique per workspace, so every posting is idempotent.
   - `ai_credit_requests`: tenant, FORCE RLS; a workspace asking for more credits (one open at a
     time). Created by #710 and resolved by #711.
2. **Debit in the usage transaction.** `UsageMeter.record` calls `CreditLedger.debit_usage` after
   the event and the monthly row are written, so the debit commits or rolls back with the usage.
   The account row is locked `FOR UPDATE` after the usage key lock and the monthly row (one order
   everywhere). The debit is `quantity × rate` rounded up to 0.0001, at the rate in force when the
   event occurred. `source_key = usage:<usage idempotency key>`, so a redelivered event debits once.
3. **No account = not metered.** A workspace without an account records usage as before; nothing is
   debited or paused. Merging this changes nothing until #707 opens accounts.
4. **Never negative.** A debit bigger than the balance takes it to 0; the rest is recorded as
   `unfunded` on the same entry (the platform ate that cost). Negative adjustments that would go
   below 0 are refused (409 `credits_would_go_negative`).
5. **Free work.** Usage of `FREE_FEATURES` (`onboarding_import`) is recorded but not debited; shadow
   work is never recorded, so never debited.
6. **Notices reuse `ai_allowance`.** Low (balance ≤ 20% of the cycle's credits) once per cycle and
   exhausted (0) once until the balance goes above 0 again, as `ai_credits.low` /
   `ai_credits.exhausted` events from the system; a top-up emits `ai_credits.topped_up`. The
   notification rule tells members with `settings:manage` using the existing `ai_allowance` kind,
   so no CHECK migration on `notifications` is needed.
7. **Trail.** Usage debits have no audit row or event of their own (the usage event is the trail
   and the entry points at it). Grants, top-ups, adjustments and expiry each write one audit row and
   one event. Nothing carries customer content.

## Consequences

- One account lock per metered event serialises a workspace's AI usage. That is acceptable at
  early-access volume; a sharded or batched balance can come later without changing the ledger.
- Entries are not partitioned until volume needs it.
- #709 pauses AI from the account and the effective credit policy (ADR 0760): `credit_pause` in
  `app/services/ai_feature_service.py` gives `credits_exhausted` (balance 0, `at_zero = pause`) or
  `credits_cap_reached` (the runaway cap); in the default mode AI carries on at 0 and the ledger
  emails the support inbox once per exhaustion (ADR 0080 amendment); #710/#711 add the workspace and
  operator APIs; #707 opens accounts, posts the early-access and monthly grants and expires unused
  credits.
- The `channel_messages` meter joins the rate card when WhatsApp lands (V1.1).
