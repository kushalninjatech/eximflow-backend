# 0377 · Duty-credit scrips: a register of credit paid in scrips, recorded, never filed

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0045 (incentives via packs), 0126 (programmes as cited pack data), 0127 (the
  verification register), 0074 (archive, not delete), 0075 (subjects, tasks), 0076
  (notifications); hard rules 2, 8 and 9
- Screens: INC-03 · Build Map: BM-153

## Context

Some incentive programmes don't pay cash: they credit a transferable duty-credit scrip. India's
RoDTEP and RoSCTL credit lands as e-scrips in the Electronic Duty Credit Ledger on ICEGATE; the
exporter uses a scrip to pay customs duty on imports or sells it to another importer, usually at
a discount, before it lapses. Finance needs a register: each scrip with its number, programme,
face value, issue and expiry dates, the claims it came from, what was used (against which bill of
entry) or sold (to whom, at what price), the live balance, and a nudge before credit lapses.

## Decision

1. **Pack data** (`app/packs/base.py`): `IncentiveProgram.scrip: ScripTerms | None` —
   `validity_months`, `transferable`, `validity_from` (`"creation"` only for now), `sources`
   (https), `verified` and `verify`. Terms validate themselves (1–120 months, sources cited, an
   unverified term says what to check). A scrip can only be recorded under a programme with terms
   (422 `programme_has_no_scrips`); a code the pack doesn't have is 422 `programme_unknown`.
2. **India**: RoDTEP and RoSCTL e-scrips are valid 24 months from creation and transferable.
   Sources, checked 2026-12-03: the Electronic Duty Credit Ledger Regulations 2021 (Notification
   75/2021-Customs (N.T.), G.S.R. 654(E), read in a Gazette copy: reg. 6(2) validity from creation
   and lapse, reg. 7 transfer to another IEC holder, whole e-scrip only, validity unchanged by
   transfer) and Notification 79/2022-Customs (N.T.) of 15.09.2022, which made one year two years
   (read through Bengaluru Customs Public Notice 09/2022). The amending notification itself
   wasn't reachable, so the terms are `verified=False` and registered (`IN-ESCRIP-VALIDITY`).
   `GET /country-packs/{code}` shows each programme's `scrip` terms.
3. **Tables** (migration 0468, all tenant data under forced RLS): `scrips` (number as the
   authority issued it, unique per tenant + programme among live scrips; pack and programme code;
   currency; `face_value`, `utilised_amount`, `transferred_amount`, `balance_amount` NUMERIC(18,4)
   with a CHECK that the balance adds up; `issued_on`, `expires_on` after it; status; notes;
   version; audit columns; `archived_at`), `scrip_incentive_links` (scrip, claim) and
   `scrip_movements` (`utilise` with the import declaration number and optionally the customs
   declaration; `transfer` with the counterparty and the price; reversal time and reason).
4. **Create** (`POST /scrips`, `Idempotency-Key`): `expires_on` defaults to `issued_on` + the
   pack's validity (clamped to the month's end). Checks, all 422: an ISO 4217 currency
   (`currency_invalid`), amounts in the currency's minor unit (`amount_precision`), expiry after
   issue (`scrip_dates`); a duplicate number is 409 `scrip_exists`. Linked claims must exist
   (`incentive_not_found`), be of the same programme (`incentive_programme_mismatch`), have their
   credit recorded — status `received` with `received_amount` (ADR 0105's "credit recorded";
   `incentive_not_credited`) — and be in the scrip's currency (`incentive_currency_mismatch`).
   `credited_total` (Σ of the linked claims' credited amounts) is shown beside the face value and
   never required to equal it: authorities net or split credit, and one claim may feed several
   scrips.
5. **Movements** (`POST /scrips/{id}/utilise`, `/transfer`, `If-Match`): amount ≤ balance (422
   `exceeds_scrip_balance`), dated between the issue date and the day before expiry (default
   today in the workspace's zone; 422 `scrip_movement_date`); a transfer needs transferable terms
   (422 `scrip_not_transferable`); its price may differ from the amount, and Σ(amount − price)
   over live transfers is reported as `transfer_discount`, never booked as a cost here. A used,
   transferred or expired scrip answers 409 `scrip_closed` before the version is compared; so
   does a movement dated on or after `expires_on` once that date has come in the workspace's
   zone, even before the expiry timer has run. An expired scrip still takes a movement dated
   before it expired (recorded late).
6. **Status** is computed, never stepped: totals come from the live movements; balance 0 is
   `transferred` when the last live movement was a transfer (it took the whole remaining balance)
   else `used`; a balance on or after `expires_on` is `expired`; otherwise `active` (untouched) or
   `partly_used`. Once the expiry timer has marked a scrip `expired` it stays expired while a
   balance is left (a late movement or a reversal doesn't bring it back); only a new expiry date
   does. **Reversal** (`DELETE /scrips/{id}/movements/{movement_id}?reason=`,
   `If-Match`) marks the movement reversed with its reason (it stays in `movements[]`) and
   recomputes, so balance and status come back exactly; reversing twice is 409
   `movement_reversed`.
7. **Edits** (`PATCH`, `If-Match`): notes, and `expires_on` only with `expiry_reason` (an
   authority's extension, a correction), kept in the audit history. A new date recomputes the
   status (an extension brings an expired scrip back) and moves the timers.
8. **Expiry**: timers `scrip.expiry` keyed `scrip:<id>:expiry:<n>` for n = 60, 15 (reminders) and
   0 (the expiry), at 00:00 in the workspace's time zone that many days before `expires_on`
   (stored as UTC), so the scrip expires on the same local day that the movement-date and status
   rules count from; dates already past aren't scheduled. Timers already set keep their time if
   the workspace later changes its zone (the status rule above keeps such a scrip expired). A reminder with a balance left raises one task on the scrip for finance (no single
   assignee) and an `expiry_reminder` notification to members with `finance:write` (their channel
   preferences; email through the outbox); on `expires_on` a scrip with a balance becomes
   `expired`. Handlers are idempotent: the task and notification keys carry the expiry date, and a
   timer whose date no longer matches, or whose scrip is used up, transferred or already expired,
   does nothing. When the expiry date moves, a timer that already fired is armed again for the
   new date.
9. **Who sees it**: scrips are finance data. Reads need `finance:read`, writes `finance:write`;
   `amounts_visible` is always true. Events (`scrip.created`, `.updated`, `.utilised`,
   `.transferred`, `.movement_reversed`, `.expiring`, `.expired`) carry the number, programme and
   status, never amounts; audit entries carry them. `scrip` is a record subject (comments, files,
   tasks, search by number) readable with finance permissions.
10. **Record only**: nothing is read from or written to ICEGATE, so no approval or outbox item is
    involved (hard rule 2 covers filings, and none is made).

## Consequences

- Another country's scrip programme is pack data (`scrip=` on its programme) plus tests.
- Indian e-scrips can only be transferred whole (EDCL reg. 7(2)); the register records what
  finance did and doesn't refuse a partial transfer. A pack flag can enforce it later.
- Scrips aren't archived through the API yet (no route in the contract); the column and the
  live-only uniqueness are there for it.
- Not tied to a legal entity yet (ADR 0130); add `entity_id` when finance per entity needs it.
