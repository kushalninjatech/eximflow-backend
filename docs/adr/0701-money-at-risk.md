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
