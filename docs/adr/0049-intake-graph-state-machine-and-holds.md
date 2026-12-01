# 0049 · IntakeGraph: a typed state machine, quarantined readers, added flags and holds

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.1, §12, §16 M2; ADR 0002, 0013, 0016, 0035, 0036

## Context

Every stored inbound message needs language handling, a second security pass, an intent with
evidence, a link to a shipment or order, routing (attachments, promises, RFQs) and an Inbox card
with suggested actions, without any model output ever choosing a recipient, an amount or an
account. ADR 0002 allows LangGraph for short workflows; LangGraph is not a dependency yet, and the
workflow is linear with three early exits.

## Decision

1. **Plain typed state machine** (`app/services/intake_graph.py`), no LangGraph: a `_State`
   dataclass, one async method per node, an explicit node table and `MAX_STEPS`. Nodes:
   `load → language → (translate) → screen → link → classify → attachments → persist`. No model
   call runs inside a database transaction; `persist` is the only write, in one tenant
   transaction (savepoints around proposals and document uploads so one refusal never loses the
   card). Re-running a message is a no-op (unique `(tenant_id, message_id)` on
   `message_analyses`); a `deferred` run (providers down, budget) writes a `deferred` row and the
   Celery task retries with the router's `retry_after_s`, up to 5 times.
2. **Hook**: the ingest task enqueues `eximflow.intake.run` on `ai_fast` after a message is stored
   — and also on a duplicate, so a crash between store and enqueue is healed by the redelivery.
3. **Language**: deterministic first (`app/services/intake/language.py`: scripts, English function
   words, Hinglish and European markers). Only text it is not sure is English goes to the
   `message_translate` reader (fast tier). The original is kept; the English rendering is stored
   at `messages/translations/<message_id>.en.txt`. Both go to the classifier as separate
   untrusted blocks.
4. **Classification** (`intake_classify`, decide tier, schema `intake_classification.v1`): intent
   (rfq, purchase_order, booking_confirmation, bl_draft, certificate, payment_advice, query,
   commitment, complaint, other), verbatim evidence, one-line summary, card facts, an optional
   promise, and three safety booleans. A new task and schema (not `message_intent.v1`) because
   the intent set differs; the old reader stays for its existing callers. Confidence stored on the
   card is `combine(model confidence, evidence quality)` where evidence quality is the share of
   quotes found verbatim (hard rule 5). Below 0.5 the card is `needs_review` and nothing is
   proposed. Malformed or injected output (extra keys) is `needs_review` with no card content.
5. **Two new risk flags** — `prompt_injection` and `suspected_phishing` — added to `RiskFlag` and to
   the CHECK constraints in migration 0023. Raised by deterministic phrases (the outbound
   scanner's injection patterns, credential-phishing patterns with a link) or by the reader's
   booleans. The reader's `mentions_bank_details_change` raises `bank_detail_change`. **Flags are
   only added**, never cleared (ADR 0036), and **every flag this pass raises holds the thread**:
   a false hold costs a person a look; acting on an injected or phishing message can cost money.
6. **Held threads**: the card is still written (status `held`), but nothing is proposed, nothing
   is auto-linked, no attachment is filed, and promises on them are only marked overdue.
7. **Suggested actions are proposals**: acknowledgements (purchase order, complaint, payment
   advice) are deterministic templates (`app/services/intake/drafts.py`) proposed via
   `ApprovalService.propose` (`smart_inbox` / `send_message`, dedupe key per message). The
   recipient is the sender's contact record, else the party's primary contact on the channel —
   master data only; nothing typed in the message is pasted into a draft except a reference
   number restricted to the reference alphabet. "Link" and "Check the attached documents" are card
   actions without an approval.
8. **Attachments** of a non-held message go through `DocumentService.upload` (virus scan, mime
   sniffing, versioning per subject + type: BL draft → `BL_DRAFT`, booking → `BKG`, PO → `PO`,
   payment advice → `PAYMENT_ADVICE`, else `OTHER`), filed under the linked shipment or sales
   order. The upload queues rendering; on the Document reading branch the render queues the first
   AI reading (ADR 0046 there), so intake enqueues no extraction task of its own.
9. **Reply drafts on request** (`POST /inbox/threads/{id}/reply-draft`): the `reply_draft` reader
   sees the last six messages (untrusted) and the member's instruction (trusted, braces stripped,
   1000 characters, in the system prompt). Text only; proposed to Approvals with the inbound
   excerpts so the outbound scanner catches copied instructions, foreign links and bank details.
   Refused (409) on held threads, threads without a party, and when no contact exists.

## Consequences

- The card exists even when the AI is down (`deferred`) or wrong (`needs_review`), so the Inbox
  never loses a message; the workflow can move to LangGraph later without changing its tables.
- Hold volume rises slightly (injection phrases in quoted mail chains hold too); acceptable per
  ADR 0036's cost asymmetry.
- `TODO(verify)`: none — no new third-party API is used.
