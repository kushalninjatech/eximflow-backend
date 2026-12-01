# 0050 · Linking by scored candidates, promise timers, product indexing via timers

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.1 steps 4-5, §11.2; ADR 0005, 0014, 0022, 0035 §9

## Decision

### Linking (deterministic, `app/services/intake/linking.py`)

Candidates come from the thread's references (regex, ADR 0035) matched in SQL against shipments
(our ref, container numbers, booking numbers, BL/CI/PI document numbers), sales orders (our ref,
PI number, the buyer's PO number, quotation refs, purchase-order refs), plus the sender's open
shipments and orders when the sender is a customer, plus catalogue products named in the text.
Independent evidence combines as `1 - Π(1 - w)`: our reference 0.90; container, booking or BL
0.85; customer PO 0.80; invoice 0.70; same customer 0.15; product on the candidate 0.10; open
0.05. A candidate owned by another customer is multiplied by 0.5, a closed one by 0.6. Party
evidence only counts when the sender is a customer — a forwarder writing about a shipment is
normal. A sales order with exactly one shipment among the candidates hands its evidence to the
shipment (the more specific link).

**Auto-link** at score ≥ 0.80 with a lead ≥ 0.15 over the runner-up; otherwise "needs linking"
with the top five candidates and their reasons on the card. Never on held threads, never over a
link a person made. The link is written by the system actor with an audit entry and an
`inbox.thread_linked` event (`by: ai`). Weights are priors: the M2 golden set (`evals/suites/
intake`) is the regression gate (linking ≥ 98%).

### Promises (`commitments` table, `intake.commitment_check` timer)

The reader reports a promise with its time expression; the due time is parsed **deterministically**
from that text (`app/services/intake/commitments.py`: "by 6 pm", "18:00", "EOD", "tomorrow",
weekdays, "kal", "shaam", "6 baje", "within 2 hours") in the sender's zone (party country, else
the tenant's). The reader's own `due_local` is used only when the text has no time and only if it
is after the message and within 60 days. The check fires 15 minutes after the due time. A later
inbound message in the thread (with a file, when a document was promised) fulfils the promise —
either when intake processes it (timer cancelled) or when the check runs. Otherwise the handler
proposes a template follow-up (`follow_ups` / `send_reminder`, dedupe per commitment) through
`ApprovalService`, in the sender's zone, without quoting the message. On a held thread, or with
no contact, it is only marked `overdue`.

### Product vectors

Products are indexed in the `products` collection (ADR 0014) through `VectorRepository`. Product
create, update and delete schedule a `products.index` timer **in the same transaction**
(`dedupe_key` per product version), which the timer dispatcher fires within a scan interval; the
handler re-reads the product and upserts (or deletes) its point. This is the outbox pattern on the
existing `timers` table: an index update is never lost and never runs for a rolled-back write.
The `outbox` table itself is not used because its dispatcher sends messages and fails other kinds.

## Consequences

- Linking is explainable (signals → reasons on the card) and testable as a score matrix.
- Indexing lags a product write by up to one timer scan (30 s); search reads Postgres for truth.
- A failed embedding call leaves the timer pending; the next scan retries it.
