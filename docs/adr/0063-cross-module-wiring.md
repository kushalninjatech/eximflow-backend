# 0063 · Cross-module wiring: commitments → follow-ups, memory facts, Purser data, advice emails, quote selection

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0050 (commitments), 0054 (follow-ups), 0057 (freight), 0058 (Purser tools),
  0060 (memory), 0042 (operations summary), 0043/0044 (payments)

## Decision

1. **Intake commitments open follow-ups.** The `intake.commitment_check` timer no longer drafts its
   own reminder. When a promise is overdue on a conversation with a party (not held), it calls
   `FollowUpService.open_commitment(key=<commitment id>, commitment_id=…, start_now=True)`: the
   follow-up (kind `commitment`, `subject_id` = the commitment) runs its first step at once, so the
   reminder goes through the same recipient/channel/language choice, quiet hours, escalation ladder
   and Approvals as every other chase. The item is a fixed label ("documents" / "update"); nothing
   from the message is pasted into the reminder; the outbound message names the shipment ref or "our
   recent correspondence". The commitment records the approval (`follow_up_proposed`) or becomes
   `overdue` when the follow-up deferred or told the owner. A later inbound message (with a file, when
   one was promised) fulfils open, overdue and chased commitments alike and resolves the follow-up at
   once; the graph's `still_needed` also checks the commitment status, so a stale step resolves itself.
2. **Follow-ups read confirmed memory.** `ConfirmedMemoryFacts` replaces `NoMemoryFacts`: party-scoped
   memory items that are `confirmed` and valid now, with a structured form
   `{"field": "preferred_channel" | "preferred_contact" | "language", "value": …, "contact_id"?}`.
   Status is filtered in SQL, re-checked by the adapter and again by the policy.
3. **Purser reads payments, tracking and freight.** `ModuleSources` (one short tenant transaction per
   call) backs `get_receivables`, `get_tracking`, and the `receivables_ageing`,
   `incentive_claims_pending` and `freight_quote_comparison` metrics, each returning the records it
   read (invoices, incentive claims, freight quotes, shipments) so answers can cite them. Receivables
   and incentives stay finance-gated; freight comparison needs cost access (ADR 0025). Without the
   sources (tests, a workspace without the modules) the tools still answer "not available".
4. **Bank payment advice emails are suggestions only.** `POST /inbox/messages/{id}/payment-advice`
   (finance:read) runs the quarantined `payment_advice_extraction` reader (no tools, bank account
   numbers redacted before the call) and returns the body of `POST /payments` with
   `source = advice_email`, the payer from the conversation's party in master data (never from the
   email), candidate invoices matched deterministically (quoted invoice/PI/PO references first, then
   the exact outstanding amount in the same currency), evidence quotes checked verbatim, a confidence
   capped by the share of evidence found, and warnings. Nothing is written. A held conversation gets
   409. Intake adds a "Check the suggested payment" action (no approval) to payment-advice cards. A
   payment recorded with `source = advice_email` is **never auto-applied**, whatever the tenant's
   auto-apply threshold: an email is untrusted and is not proof the money arrived.
5. **Choosing a freight quote.** `POST /freight-quotes/{id}/select` proposes `select_freight_quote`
   (freight_quotes automation, money = landed cost, decision). The outbox handler
   `approval.select_freight_quote` re-checks the quote (received, checked by a person, unexpired, with
   a landed total; otherwise `refused`), marks it `selected` (another selected quote for the same
   shipment and lane goes back to `received`) and drafts the booking request to the provider through
   Approvals (FreightGraph's booking request). Idempotent; the booking message still needs a person.
   The dispatcher no longer fails these items with `no_handler`.
6. **Operations receivables.** The summary's receivables block comes from `ReceivablesService.summary`
   (outstanding and overdue per currency, ageing buckets, overdue count, reminders waiting,
   realisation open), with amounts only for finance (ADR 0044).
7. **Redaction keeps record ids.** UUIDs are protected before PII redaction: a UUID whose digit groups
   formed a Luhn-valid run was redacted as a card number in tool results, so Purser could not cite
   the record (an intermittent empty citation set).
8. **Purser quotation drafts (#632).** `approval.change_buyer_commitment` runs
   `handle_purser_quotation` when the payload's `document_kind` is `quotation` (other buyer
   commitments still fail with `no_handler`); it creates a draft quotation through
   `QuotationService.create` in the approval's entity (else the workspace default), as the
   approver. It is idempotent through `quotations.source_approval_id` (partial unique index per
   tenant), and a handler's `ConflictError` code that is a known outbox error
   (`quotation_entity_out_of_scope`, `quotation_draft_invalid`) becomes the item's failure code.

## Consequences

- Other decision kinds without an internal handler (`change_buyer_commitment`, `move_money`, …)
  still fail visibly with `no_handler`; each needs its own handler when its effect is defined.
- Payment advices are read from the email text; advices that only arrive as a PDF attachment go
  through Document reading (`document_fields_payment`) as before.
