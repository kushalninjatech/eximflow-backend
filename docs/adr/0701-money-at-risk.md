# 0701 · Money at risk

- Status: accepted
- Date: 2026-12-11
- Screens: HOM-04 · Ticket: #661 · Migration 0816 (the ticket's reserved 0702 was stale)
- Extends: ADR 0700 (alerts feed), ADR 0123 (owner dashboard), ADR 0103 (base-currency figures)

## Context

Owners want one number: the money the business is about to lose or has left unclaimed, and the
records behind it, each with the next step. Most of the rules already exist as alert-feed sources
(proceeds deadlines, realisation certificate missing, forward cover maturing, incentives not
credited, LC presentation window closing). Two money kinds the feed declared had no source yet:
incentives not claimed and duty-credit scrips expiring.

## Decision

1. **Deterministic only.** Each line is a feed rule's `RawAlert` with its amount; the money list
   calls the rule functions (`app/services/alerts/sources/*`), never copies them. No model call.
   AI ordering, sentences and drafted follow-ups (#671) sit on top; with AI off this list is the
   manual twin.
2. **Kinds** (`MoneyAtRiskKind`): `incentive_unclaimed`, `incentive_not_credited`,
   `scrip_expiring`, `proceeds_deadline` (the feed's passed and near kinds as one), `ebrc_missing`,
   `forward_cover_unused`, `lc_presentation_closing`. Amounts of 0 and alerts without an amount
   are never listed.
3. **Two new feed sources** (`sources/money_at_risk.py`): `incentive_unclaimed` (eligible or
   blocked claim with an expected amount; info, warning within 30 days of the claim deadline,
   critical once passed) and `scrip_expiring` (open scrip with a balance expiring within 90 days;
   warning, critical within 15). Both read `finance:read`, write `finance:write`. Scrips have no
   legal entity: a member limited to entities gets none (as forwards in #668).
4. **Key** = the alert key with the money kind; for proceeds `proceeds_deadline:<type>:<id>` for
   both passed and near, so a snapshot row survives the move from near to passed.
5. **Who sees what.** `GET /money-at-risk` needs `finance:read`; a kind is listed only when the
   member may read its feed source; entity scope is applied inside the sources' queries.
6. **Order**: base amount desc (lines without a base amount after, by their own amount desc),
   then due date asc (none last), then key. At most 200 lines; totals count every line.
7. **Figures** follow the dashboard exactly: `Amount`, `Figures`, `merge` and `listed_rates` moved
   unchanged to `app/services/money_figures.py`; one listed rate per currency as of today; a figure
   with a currency lacking a rate has no base value (`missing_rates`).
8. **Recovered.** A nightly snapshot per workspace (beat `money-at-risk-snapshot`, 02:41 UTC, fan
   out, one task per workspace; system actor, every kind, no entity scope) upserts
   `money_at_risk_items` per live key (`first_*`, `last_*`) and resolves rows whose item is no
   longer produced from the record now:
   - claim received in full → `recovered`; rejected or expired → `lost`; else `cleared` (an
     unclaimed claim that is now claimed moves into `incentive_not_credited`, so it is not counted
     twice);
   - scrip used or transferred → `recovered`; expired → `lost`;
   - invoice paid, realisation complete or certificate linked → `recovered`;
   - forward utilised → `recovered`; expired or cancelled → `lost`;
   - LC with a lodged bank submission → `recovered`; expired, closed or cancelled without one →
     `lost`;
   - anything else (archived, cancelled, record gone) → `cleared`.
   **One recovery per money:** a realisation row whose source invoice already has a `recovered`
   row (from an earlier run or this one) resolves `cleared`, not `recovered`; the paid invoice
   counted that money. **Partial recoveries** count the last outstanding amount flagged (a
   shortfall or balance that shrank before the item ended counts what was last at risk).
   **Capped rules:** every rule reads at most `MAX_PER_SOURCE` (200) records; when a rule returns
   that many, the list says `truncated: true` and the snapshot resolves none of that kind's rows
   (items past the cap are still there, only not read), so they are never marked `cleared` and
   reopened later. Resolutions are written in one statement per resolution.
   `recovered_amount` = the last amount flagged. The `recovered` figure is Σ of it for rows
   resolved `recovered` in the fiscal year to date. A resolved row produced again reopens. A second
   run with the same records changes nothing. One `money_at_risk.refreshed` event per run; no
   audit rows (bookkeeping), except `POST /money-at-risk/refresh` (`finance:write`), which runs the
   snapshot in the request transaction and writes one audit row (subject `money_at_risk`, the
   workspace id) and the event.
9. **Restricted members.** `recovered` is null for them (the table is workspace-wide). Their
   refresh still snapshots the whole workspace (the entity filter is lifted for the snapshot inside
   the tenant's RLS session) so it never resolves other entities' rows by mistake; the response is
   their own scoped list.
10. **Dashboard.** `OwnerDashboard.money_at_risk` = `{total, recovered, count, href}` at the
    dashboard's listed rates (same rule, same figures as the list); null without `finance:read`.

## Consequences

- New money kinds are a rule function plus one entry in `RULES`; no migration unless the snapshot
  table's kind CHECK needs the value.
- The nightly job is the only writer besides refresh; the list itself never writes.

## #672 refunds held and bank charges

Two kinds without an alerts-feed kind behind them (`NO_FEED_KINDS`), appended after the seven, so
`kinds` lists nine. Their rule functions return items directly (`refunds_and_charges.py`); `RULES`
still names a feed kind per money kind, only to decide who may read it (both `finance:read`). No
new alert kinds and no Approvals drafts.

1. **Refunds held (`refund_held`).** A claim is a candidate when its pack programme has
   `kind is REFUND` and `opened_by_fact` set (refunds paid automatically from the export
   declaration; today only IN `IGST_REFUND`; CN/EU refunds are never "held"): pack data, no country
   branch. Held = status `eligible` with no blockers, `claimed` or `sanctioned`; a currency and a
   declaration date; owed = `coalesce(claimed, expected) − coalesce(received, 0) > 0`; declared
   `REFUND_HELD_AFTER_DAYS` (30, EximFlow's alert threshold, not a legal period) or more ago.
   `blocked` claims stay `incentive_unclaimed` (clear the blocker); received short stays
   `incentive_not_credited`. Due = declaration date + 30; action `follow_up_refund`.
2. **One item per claim.** A claim listed `refund_held` drops its `incentive_unclaimed` /
   `incentive_not_credited` item (asking for the incentive kinds alone still computes the held
   refunds for this). The alerts feed is unchanged. In the snapshot the old kind's row resolves
   `cleared` (it moved kind); the `refund_held` row resolves `recovered` when the claim is received
   in full, `lost` when rejected or expired, else `cleared`. Received is recorded by a person
   (`PATCH /incentives/{id}`); matching a bank receipt to a refund claim is a follow-up.
3. **Bank charges above the tariff (`bank_overcharge`).** New entity-scoped table
   `bank_charge_tariffs` (one row: what the bank may deduct from one inward remittance on one
   company account, one currency, from a date): `fee = flat + percent/100 × (amount +
   bank_charges)`, then min, then max, then `× (1 + tax/100)`, half-up to 2 dp = agreed. A receipt
   with a `bank_account_id` and `bank_charges > 0` uses the live tariff of that account and
   currency with the latest `effective_from` on or before its value date; no tariff, no finding;
   never converted. Listed when `bank_charges − agreed > max(1% of agreed, 0.01)` and the value date
   is within `BANK_CHARGE_DISPUTE_DAYS` (90); due = value date + 90; action
   `dispute_bank_charges`. Snapshot rows always resolve `cleared` (EximFlow has no record of the
   bank's refund; a dispute-outcome follow-up adds `recovered`/`lost`).
4. **Tariffs are immutable.** A change is a newer tariff whose `effective_from` is later than every
   live one of the account and currency (409 `tariff_not_latest`), so history is never rewritten;
   `DELETE` archives (`If-Match`). An archived account takes none (409 `bank_account_archived`).
   Audit subject `bank_charge_tariff`; events `bank_charge_tariff.created` / `.archived`.
5. **The pre-check reason.** The `refund_held` sentence takes a `reason` param, empty today; #864
   fills it with its shipping-bill vs GSTR-1 mismatch.

## #876 bank charge disputes

Orchestrator s18 decisions (2026-12-11), recorded by #876:

1. **One live answer per receipt.** New entity-scoped table `bank_charge_disputes` (not columns on
   `payments_received`): `outcome` `refunded` (with `refunded_amount > 0`) or `declined` (no
   amount), `answered_on` (the refund credit or the refusal), `bank_reference`, `notes`; the
   receipt's currency copied at insert; `entity_id` from the receipt by the `set_entity_id`
   trigger. Answers are immutable: archive one (`If-Match`) and record a new one. Routes
   `GET/POST /payments/{payment_id}/charge-disputes`, `DELETE …/{dispute_id}`; errors
   `no_bank_charges`, `refund_above_charges`, `dispute_exists`, `already_archived`. Audit subject
   `bank_charge_dispute`; events `bank_charge_dispute.recorded` / `.archived`.
2. **What may be recorded.** Any receipt in the caller's scope with `bank_charges > 0` (no tariff
   or open finding needed). A refund is in the receipt's currency, never converted, and at most its
   bank charges; a refund of 0 is `declined`.
3. **Listing.** `bank_overcharge` lists only receipts without a live answer (`NOT EXISTS` in
   `charged_receipts`, so the `MAX_PER_SOURCE` cap counts open receipts only).
4. **Resolution.** A `bank_overcharge` row no longer produced resolves from the receipt's live
   answer: refunded → `recovered` with `recovered_amount = min(refunded_amount, last_amount)`
   (money refunded beyond the overcharge was not the item; partial refunds are `recovered` with
   the partial amount); declined → `lost`; no answer → `cleared` (as #672). Never `lost` without a
   record.
5. **Late answers re-resolve.** Every snapshot re-checks every resolved `bank_overcharge` row whose
   item is not produced against the receipt's live answer, and updates the ones whose resolution or
   recovered amount differs (`resolved_on` = today): a late refund turns `cleared` into
   `recovered`, an archived answer turns `recovered`/`lost` back into `cleared`. Rows still produced
   are left to the upsert (it reopens them). The pass is skipped while the kind hit its cap (a row
   past the cap may still be live), as `to_resolve` does for open rows.
6. **Out of scope.** No accounting entry, no change to `payments_received` (an imported refund
   credit is a separate receipt), no alert kind, no Approvals draft (#671 drafts the letter).
