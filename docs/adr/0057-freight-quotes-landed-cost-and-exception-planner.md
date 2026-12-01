# 0057 · Freight quotes (landed cost, recommendation) and the ExceptionPlanner

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.8, §8.12, §16 M9; ADR 0002, 0016, 0023, 0025, 0026, 0031

## Decision

### Freight quotes

1. **Model.** `freight_quotes` (lane origin/destination UN/LOCODE, ISO 6346 equipment, container
   count, provider party from master data, optional shipment, validity, transit, free days at
   both ends, per diem after free time, status `requested → received → booking_requested`,
   source manual / email / ai with evidence, confidence, model and prompt version) and
   `freight_quote_lines` (charge code OCEAN, BAF, CAF, PSS, GRI, LSS, EBS, WRS, ETS, THC, DOC,
   SEAL, ISPS, DO, CUSTOMS, OTHER; side freight / origin / destination; basis per container / per
   BL / per shipment; unit amount, quantity, currency, amount).
2. **Landed cost** (`app/services/freight/landed_cost.py`, pure Decimal): per-container charges ×
   containers, others once; each line rounded once, half up, to its currency's minor unit; totals
   are exact sums (ADR 0023). Several currencies → no landed total (`mixed_currency`); no FX is
   ever assumed.
3. **Comparison and recommendation.** Quotes for the lane and equipment in the most common
   currency are compared; expired, unchecked AI-read, mixed-currency, no-ocean-freight and
   other-currency quotes are listed with the reason. Free days are valued against the quote with
   the fewest: `(free days − baseline) × per diem × containers`, with the quote's own per diem or one
   the caller assumes. Tags: cheapest (landed), fastest (transit), most free days, best value
   (lowest landed minus free-days value; ties → faster → cheaper → older). The recommendation is
   the best-value quote, with its reasons as display strings.
4. **Requests, replies, bookings.** A rate request creates a `requested` quote per provider and
   proposes a message (`freight_quotes` / `send_message`) to the provider's primary email contact
   — providers without one are skipped and reported. A reply is read by the quarantined
   `freight_quote_extraction` reader (amounts as decimal strings, `extra="forbid"`); each charge's
   quoted evidence is checked verbatim against the message, confidence = min(model, share of
   charges with evidence), and the quote always `needs_review` until a person confirms or corrects
   it (ADR 0031 §4). A booking request is a drafted message to the provider through Approvals
   (not `select_freight_quote`: the dispatcher has no handler for decision outbox kinds yet, and a
   message is what actually commits the booking). Booking needs a received, confirmed, unexpired
   quote; it happens once.
5. **Visibility.** Quotes are what we pay: every freight endpoint and exception plans (they show
   alternative quotes) need cost access (`finance:read` or `trade:write`, ADR 0025); activity
   events carry no amounts.

### ExceptionPlanner

6. **Options are code** (`app/services/tracking/recovery.py`, pure): rolled container → priority
   loading (fee unknown, no delay), next sailing (no extra freight; delay from the tracked next
   vessel or a weekly service), rebook with the best valid alternative quote on the lane from
   another provider (cost = difference to the current quote in one currency, else its landed cost;
   delay = a week plus the transit difference). Missed cut-off → late acceptance, next sailing,
   rebook. ETA slip / transshipment delay → inform the buyer, expedite on arrival, monitor (48 h).
   Buyer impact: none (0 days), minor (≤ 3), major (> 3). Each option lists its messages
   (recipient role: customer, booked carrier/forwarder, quote provider — parties from master
   data), a task and follow-up timers.
7. **Wording by a reader.** `recovery_wording` words each message slot from the facts, passed as a
   data block (names in master data are typed by people). Missing or invalid slots fall back to
   deterministic templates; plans opened automatically during tracking ingest use templates only
   (no model call inside that transaction). The run id is kept on the plan.
8. **A person picks.** `POST /shipments/{id}/exceptions/{id}/choose` (If-Match optional) proposes
   every message through `ApprovalService.propose` (`live_tracking` may now propose
   `send_message` as well as `send_buyer_update`), adds the task through the coordinator
   (`source = ai`) and schedules `exception.follow_up` timers whose handler adds a follow-up task.
   The plan becomes `resolved` with the approval, task and timer ids; nothing is sent until each
   draft is approved (or a tenant policy allows that exact action).

## Consequences

- FX-aware comparison and a `select_freight_quote` outbox handler are follow-ups.
- Missed-cut-off plans are requested by a person (risk already flags passed cut-offs); only rolled
  containers open a plan automatically.
