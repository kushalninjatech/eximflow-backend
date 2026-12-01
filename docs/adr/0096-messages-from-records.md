# 0096 · Messages from records: the person sending is the approval

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0026 (approvals), 0027 (outbox), 0035/0040 (Composio delivery), 0080 (manual twins)
- Implements: API_PLAN §13 `POST /messages`, `GET /messages?subject…`; checklist §4.14; MSG-01
- Amended by: ADR 0108 (§6: attachments are sent; §7: template variables are sent, and one
  WhatsApp file inside the 24-hour window)

## Decision

1. **Recipients from master data only** (hard rule 3): a request names a party and its contact
   ids; the schema refuses any address field (extra fields are 422). The party must be live and
   active, every contact must be that party's and have an address on the channel, else 422
   `recipient_not_found` / `recipient_no_address`. The approval re-resolves, and the dispatcher
   re-checks at send time (ADR 0026 §1).
2. **The send is the approval** (hard rule 2). `ApprovalService.record_person_send` records an
   approval with `automation = manual`, `route = route_reason = sent_by_person`, `status =
   approved`, `decided_by` = the sender, `final_payload` = what goes out. It is not an automation:
   no policy, no earned-autonomy stats, no AI feature; `manual` is a value of `approvals.automation`
   only (the `AutomationKey` enum, policies and the automations screen are unchanged). Sending needs
   `approvals:decide` and write access to the record it is sent from (subject registry).
3. **First contact** is never automatic: a message to a contact who has never received one is 409
   `first_contact_unconfirmed` (with the names) until the request says `confirm_first_contact`;
   the approval then carries `first_contact` and the risk flag.
4. **Outbound scanner** runs on the text as for any draft (other parties' prices, bank details to
   non-banks, foreign links, injection phrases, copied inbound instructions for replies); any
   finding refuses the send (409 `scan_blocked` with the codes): the person edits and resends.
5. **Undo window and scheduling**: the outbox item waits `OUTBOX_UNDO_WINDOW_S` (or until `send_at`,
   ≤ 30 days ahead), cancellable with `POST /outbox/{id}/undo` (which records no feedback for a
   manual send). A person chose the time, so quiet hours don't hold it; the per-recipient rate
   limit still applies.
6. **Attachments** are documents the sender may read, current (409 `attachment_superseded`) and not
   archived, ≤ 20 MiB together. TODO(verify): Composio's Gmail `attachment` argument needs a file
   uploaded to Composio first (`s3key`); until that flow is verified the Composio sender keeps
   refusing attachments (`attachments_unsupported`, ADR 0040 §8) rather than sending without them.
7. **WhatsApp**: one contact per message, no attachments, no subject. Outside the 24-hour customer
   service window (no message from that number in the last 24 h; Meta's rule, verified on
   developers.facebook.com 2026-12-01) only a template WhatsApp approved may be sent: the message
   template must name it (`whatsapp_template_name` + language), else 409
   `whatsapp_window_closed`. The template's body variables (`whatsapp_parameters`, merge fields)
   travel with the outbox item. TODO(verify): the `components` shape of Composio's
   `WHATSAPP_SEND_TEMPLATE_MESSAGE`; until then templates with variables fail visibly
   (`template_parameters_unsupported`) and templates without variables send.
8. **`outbound_messages`** records what was sent from which record (subject, party, contacts,
   subject line, body, attachments, template, thread, approval, outbox item, `send_at`); its
   delivery state is the outbox item's, read when shown (`scheduled`, `queued`, `sending`, `sent`,
   `failed`, `cancelled`). The record gets an audit entry and a `message.queued` event.
9. **Communication log** (`GET /messages?subject_type=&subject_id=`, SHP-03l, PTY-03j): messages
   sent from the record (for a party also those sent to it, for a conversation its replies) and
   inbound messages of the conversations linked to it (shipment, sales order, party), newest first,
   one keyset cursor over both. Read access to the record is enough.
10. **Replies stay in their thread** where the provider allows: an email reply carries the
    conversation's provider thread id, used only when the sending account is the one the
    conversation arrived on (Gmail `GMAIL_REPLY_TO_THREAD`).

## Consequences

- Every outbox message item still traces to a person's decision or to the exact policy that
  allowed it; the outbound property test holds unchanged.
- A downgrade of migration 0053 deletes person-sent approvals (and generated bills of exchange /
  bank letters and their templates), as migration 0026 does for the actions it added.
