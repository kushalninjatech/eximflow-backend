# 0378 · Claims: a register of claims received and filed, with a workflow and time bars

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0023 (rounding once), 0025 / 0145 (who sees margins), 0074 (archive, not delete),
  0075 (subjects), 0081 (`/claims`), 0354 (insurance policies)
- Screens: CLM-01, CLM-02 · Build Map: BM-155

## Context

Trade goes wrong: a buyer claims short weight or off-spec goods (a claim **received**, against
us), or we claim from an insurer, a carrier or a supplier (a claim **filed**). Today amounts,
deadlines and outcomes live in email. The register makes every claim a record with its trade,
amounts, dates, owner, status workflow and the nearest hard deadline (the **time bar**), and
reminds the owner before it passes. Evidence, settlement and recoveries come next; insurer and
convention rules come with the cargo and credit insurance work.

## Decision

1. **`claims`** (RLS, versioned, archivable): `ref` from the `claim` series (`CLM/{fy}/{seq:4}`,
   taken at creation); `kind` (`quality`, `quantity`, `transit_damage`, `credit_insurance`,
   `other`), `direction` (`received` | `filed`), `status`, `title`; the counterparty (an optional
   party, whose legal name and country are copied onto the claim, or a typed name and country;
   a role: buyer, insurer, carrier, supplier, other); the trade (`shipment_id`, `sales_order_id`,
   `invoice_id`, checked to exist in the workspace, 404 otherwise; the create and update bodies
   also accept the frontend's `shipment_ref` / `sales_order_ref` / `invoice_ref` and resolve them
   to the record, 404 when none matches); `policy_id` (no foreign key yet; checked against live
   insurance policies, 404); one `currency` with `claimed_amount` (> 0), `assessed_amount`,
   `agreed_amount`; `fx_rate`; the dates (`incident_date`, `discovered_on`, `notified_on`,
   `due_date`) and deadlines (`notice_due_on`, `suit_due_on`); description, quantity affected
   (value + unit), root cause (11 causes), corrective action, the survey (JSONB validated by
   `ClaimSurvey`), owner, rejection and withdrawal reasons. **`claim_events`** (RLS) is the
   claim's own timeline: created, each status move with its reason, edits, survey updates.
2. **Workflow.** `draft → lodged → surveying ⇄ negotiating → agreed → settled`:

   | from | to (by `POST /claims/{id}/transitions`) |
   |---|---|
   | draft | lodged, rejected, withdrawn |
   | lodged | surveying, negotiating, rejected, withdrawn |
   | surveying | negotiating, rejected, withdrawn |
   | negotiating | surveying, agreed, rejected, withdrawn |
   | agreed | negotiating, rejected, withdrawn |
   | rejected | negotiating (claims we filed only: we dispute the rejection) |
   | settled, withdrawn | — |

   `rejected` and `withdrawn` are reachable from every open status and need a reason of at least
   10 characters (422 `reason_required`), as does reopening a rejected claim; reopening clears
   `rejection_reason` (the rejection and its reason stay on the timeline). `to: settled` is
   422 `use_settlement`: only the settlement work sets it. Anything else is 409
   `invalid_transition`. A closed claim (settled, rejected, withdrawn) can't be edited (409
   `claim_closed`). The status is checked before the version (a stale `If-Match` on a refused move
   still gets the meaningful 409).
3. **Time bar.** The deadlines are dates on the claim: `notice_due_on` = `discovered_on` + N days
   (N = the linked marine policy's `notice_days`, else 30, the constant `DEFAULT_NOTICE_DAYS`;
   never a legal limit), recomputed when the discovery date or policy changes. The ticket names a
   workspace setting `claims.notice_days`; no settings store for claims exists yet, so 30 is a
   constant for every workspace and the setting is a follow-up (a `claim_settings` row like
   `buying_settings`, read here in place of the constant);
   `suit_due_on` entered by a person (the cargo insurance work adds convention data); and, for
   credit insurance only, `due_date`. `time_bar` = the earliest of those set, while the claim's
   deadlines are open: not settled, not withdrawn, and not rejected unless we filed it (a filed
   claim can be disputed after a rejection). Archived claims have none.
   **Reminders**: a `claim.time_bar` timer 7 days and 1 day before the time bar (start of the day,
   UTC), dedupe key `claim:<id>:time_bar_<n>d:<time bar>`. Each fires once per deadline date; a
   write that moves the time bar cancels the pending ones for the old date and arms new ones
   (`rearm`); one whose day has passed isn't armed. The handler raises a task on the claim
   assigned to its owner (the person who recorded it, unless another active member is chosen;
   the owner must hold `trade:write`, else 422 `owner_cannot_write`, so the task is one they can
   act on),
   with the timer's dedupe key (a redelivery adds nothing), and an event. A stale reminder (claim
   closed, archived or time bar moved) does nothing.
4. **Money and visibility.** `claimed`, `assessed`, `agreed` are `{amount, currency}` in the claim's
   one currency (422 `claim_currency` when one differs, including the survey's assessed loss, and
   when the claimed currency changes while a stored amount is left in the old one; an unknown
   code is 422 `claim_currency` too); amounts respect the currency's minor unit
   (`amount_precision`). `claimed_base` = claimed × `fx_rate` in the workspace base currency, rounded
   once: `fx_rate` is the one entered, else the workspace FX rule at recording (newest rate at most
   30 days old, `FX_MAX_AGE_DAYS`; none → null rate and null `claimed_base`), refreshed when the
   currency changes or the rate is cleared. A claim in the base currency has `claimed_base` =
   claimed. `recovered` and `net` are zero and `settled` null until the settlement work.
   The amounts of **received** claims are a margin matter: they show to a policy that sees
   margins (fixed roles: `finance:read` or `trade:write`; asked through `field_visible(policy,
   MARGIN, SALES_ORDER)`, a received claim's cost lands on the sale). Others get
   `amounts_visible: false` and null money (claimed, assessed, agreed, recovered, net,
   claimed_base, fx_rate, the survey's assessed loss); board totals then sum filed claims only.
   Filed claims' amounts show to every reader. Audit entries of received claims withhold the
   amount fields (`{"changed": true}`) because record history isn't redacted for claims yet.
5. **Board.** `GET /claims?group_by=status|kind|direction` returns `ClaimBoard {groups, total}`:
   groups in workflow order (empty ones left out), each with its count, its claimed totals per
   currency (never one mixed total; one GROUP BY in SQL) and its newest claims (`limit` per group,
   default 50; one windowed query). Without `group_by` the list is a cursor page, newest first,
   filtered by `q` (reference, title, counterparty), `kind`, `direction`, `status` (repeatable),
   `party_id`, `shipment_id`, `policy_id`, `open` and `include_archived` (admins only).
6. **Archive** (`DELETE`, `If-Match`): drafts, rejected and withdrawn claims; a settled claim stays
   on record (the ticket's 409 `claim_in_use`), and one in progress (lodged, surveying,
   negotiating, agreed) is withdrawn first, refused with the same 409 `claim_in_use` (message
   "withdraw it before archiving", `details.status` names the status). This goes beyond the
   ticket's "once settled" on purpose: it is the frontend's own rule (`logic.ts`
   `archiveRefusal` answers `withdraw_first` for every status but draft and the closed ones, and
   CLM-02 hides archive for them), so the screen never sends that DELETE, and an archived claim
   can't be in progress with live deadline reminders. The frontend mock's code is
   `withdraw_first`; the API answers `claim_in_use`, the one archive code the contract names, and
   the "[FE] Claims on the real API" ticket maps it. Archiving cancels the reminders.
7. **Permissions and events.** `trade:read` reads, `trade:write` writes. `claim` is a record subject
   (files, comments, tasks, history, search by reference and title). Events `claim.created`,
   `claim.updated`, `claim.status_changed`, `claim.archived`, `claim.time_bar_reminder` carry the
   reference and statuses, never amounts. Nothing leaves the company from here: no approval, no
   outbox.

## Consequences

The frontend's types are followed field for field; reads add `status_label`, `currency`,
`sales_order_id`, `invoice_id`, `notice_due_on`, `suit_due_on`, `due_date` (on the list row too)
and `amounts_visible`. The frontend allows `transit_damage` received; the rule here refuses it
(422 `claim_direction`). The frontend's `types.ts` says `claimed_base` is null for a claim in the
base currency; here it equals the claimed amount (§4), which the frontend ticket adopts. The
frontend lets a settled claim be archived; the ticket's rule refuses it (§6). Evidence, settlement and recovery shapes are published now and stay
empty until their tickets. A dedicated `claim` resource in the access policy (and its record
history redaction) needs a change to `app/core/access_policy.py`; until then the margin rule above
applies.
