# 0054 · Follow-ups: triggers, escalation ladder, recipient choice, quiet hours

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §8.7, §10, §11.2; builds on ADRs 0002, 0022, 0026, 0027

## Decision

1. **One chase per awaited thing** (`follow_ups`, unique `dedupe_key`), each run recorded in
   `follow_up_steps` (step, outcome, tone, channel, contact, language, approval, route, reasons).
   Triggers:
   - the cut-off reminder timer (T-48/24/6 h, ADR 0022) now also chases the booking's forwarder
     (else carrier) about that cut-off and scans for missing documents;
   - missing required documents come from the rule-pack engine (never a model): mandatory
     documents due by the next stage, provided by a third party (buyer, supplier, forwarder,
     carrier) and not yet among the shipment's current documents; the scan re-runs daily
     (`follow_up.missing_documents`) and also closes chases whose item arrived;
   - commitments from intake: `FollowUpService.open_commitment(key, item, party_id, due_at)` for
     the inbox module (party from master data); the chase starts at the due date
     (`follow_up.commitment_due`).
2. **FollowUpGraph is plain Python** with typed state and explicit nodes/edges (load → still
   needed? → step → recipient → quiet hours → draft → propose → record). It makes no model call,
   so LangGraph and a checkpointer would add a dependency and nothing else; a run ends at the
   approval it proposes (ADR 0002).
3. **Escalation ladder**: reminder → firmer reminder → notify the owner (a task assigned to the
   shipment owner + an event to them) → suggest a call (a task naming a contact with a phone).
   Cut-off chases advance on the shipment's own reminders; the last rung, and every rung of other
   chases, is timed by `next_due` (interval `FOLLOW_UP_STEP_INTERVAL_H`, default 24 h, halfway to
   the deadline when that is sooner, never under an hour). No party or no reachable contact skips
   straight to telling the owner.
4. **Contact, channel, language** from master data and CONFIRMED memory facts only, through the
   `MemoryFactsSource` port (the memory module is built in parallel; `NoMemoryFacts` until then):
   memory's preferred contact, else the primary contact; memory's channel for that contact, else the
   contact's, else the party's preferred channel, else whichever address exists (email first);
   language from memory, contact, party, workspace locale (en/es/de/fr wording, else English).
   Proposed memories are filtered out again in the policy, so they can never influence a draft.
5. **Tone** by relationship (customers and banks courteous and never "urgent"; partners plain) and
   the number of reminders already drafted; a deadline within 12 h is at least firm. Messages are
   assembled from fixed, translated sentences (`copy.FOLLOW_UP_MESSAGES`), never free-written.
6. **Quiet hours** (`OUTBOX_QUIET_HOURS_*`, recipient's zone from the party's country): a step that
   falls in them is deferred to their end, unless the deadline itself falls inside them; then the
   draft is made now with the `quiet_hours` risk flag, which forces a person's approval.
7. **Approvals route every draft** (`follow_ups` × `send_reminder`, recipients as party + contact
   ids, dedupe key per step). "Act, then tell me" applies only when the workspace's policy allows
   exactly that action for that recipient class and it isn't a first contact; the 30 s undo window
   and the outbox's own quiet hours and rate limits then apply (ADRs 0026, 0027).
8. API: `GET /follow-ups` (open and snoozed by default, with the next step and its label),
   `GET /follow-ups/{id}` (with steps), `POST /follow-ups/{id}/snooze` (1 h to 30 days) and
   `/stop` (with a reason), both accepting `If-Match`.

## Consequences

- Nothing is chased twice for one trigger: approvals dedupe per step, tasks per follow-up and tag,
  timers per key.
- Commitment extraction itself belongs to the inbox module; it calls `open_commitment`.
