# 0453 · E-invoice send and share gate: an in-scope invoice leaves only with its reference

- Status: accepted
- Date: 2026-12-05
- Extends: ADR 0281 (invoice tax treatments and e-invoice references, §8 and the #60
  amendment), 0391 (share links), 0096 (messages from any record), 0357 (document sets)
- Screens: INV-02 (record the reference), MSG-01 (send), DOC-10 (document set send), SHP-21
  (share link), AI-02…AI-06 (approve) · Ticket: #496 (epic E06)

## Context

Under several e-invoicing schemes an invoice in scope isn't a valid invoice until the scheme has
given it a reference: India's IRN (CGST rule 48(5): an invoice issued without an IRN "shall not be
treated as an invoice"), Mexico's CFDI, Italy's SdI, Poland's KSeF, the UAE's PINT AE. The #60
amendment of ADR 0281 stopped finalise from refusing a missing reference, because finalise assigns
the number the reference is built from. The check belongs where the invoice reaches the buyer:
when its document leaves the company.

## Decision

1. **The fact is the snapshot, not the live scope.** Finalise stores
   `invoices.tax_treatment.e_invoice = {"scheme", "label", "required": true}` when the treatment
   names a scheme and the seller entity was in scope on the issue date (else `null`). The gate
   reads only that snapshot (`invoice_tax.checks.send_reference_problem`, pure). A scope answer
   changed after issue doesn't change an issued invoice. Proformas (never `e_invoice`), drafts,
   cancelled invoices and invoices without a snapshot (issued before #60) are never gated.
2. **A gated invoice** is a commercial invoice, issued (not draft, not cancelled), whose snapshot
   requires a reference, with no reference of that scheme recorded (blank, or recorded under
   another scheme; compared trimmed and case-insensitively).
3. **An invoice document** is a `CI` document, in any state (current or an earlier, superseded
   version, archived or not), whose shipment has at least one gated invoice. Documents reach
   invoices only through the shipment (the CI prints the invoice's number by the same link); with
   several invoices on one shipment, any gated one gates the CI, because the CI can't say which
   one it prints. A merged document set (`DOCUMENT_SET`) counts when any of its items is a CI of
   such a shipment, also whatever the item's state, because the merged file already shows it.
   The ticket said "current, not archived CI only"; that was widened after review because an
   earlier version prints the same invoice number and not every path refuses one: a person's
   send refuses superseded and archived attachments before the gate, but an approval's
   attachments (an automation's proposal, an approver's edit, or a proposal whose CI was
   replaced after it was made) and a share link naming a superseded document are not checked for
   state. A whole-shipment share link names the shipment's current, not archived CIs, because
   those are what its page shows.
4. **Gated paths (409 `e_invoice_reference_missing`):**
   - P1 a person's send (`POST /messages`, inbox replies, shipping instructions:
     `MessageService.send`), after the attachment checks and before `record_person_send`, so no
     approval, outbox item, message, audit row or event is written;
   - P2 a document-set send, through P1 with the merged document;
   - P3 a person approving a drafted message (`ApprovalService.approve`): checked in
     `_check_attachments` on the *edited* payload, before the scan, the outbox and the status
     change, so an approver can't add the CI in an edit; the approval stays `pending` with its
     version;
   - P4 an automation's proposal: **flagged, not refused.** The risk flag
     `e_invoice_reference_missing` is added before routing, so `decide_route` always asks a
     person (`risk_flags`), and that person's approval is refused (P3) until the reference is
     recorded. Raising inside an automation would break its job;
   - P5 share-link create (`POST /share-links`): a document-set link naming an invoice document,
     or a whole-shipment link on a shipment that has one (the public page shows the shipment's
     final documents, ADR 0391 §2). Checked after every existing 4xx check (permission first),
     before the token exists.
5. **Not gated, and why:**
   - P6 the public share page (#222) and P7 the portal for outside users (#182 and after) aren't
     built yet; granting a shipment isn't sending the invoice (see 7);
   - P8 payment reminders carry no document, only the invoice number; if one ever attaches the CI,
     P3/P4 catch it;
   - P9 member downloads, document generation, compose finalise, report exports, accounting sync,
     bank submissions (records only) and webhooks: nothing leaves the company, or it goes to the
     company's own systems. A member who downloads the file and emails it outside EximFlow can't be
     gated;
   - P10 drafts: no snapshot and no number yet.
6. **Recording after payment (the manual twin).** `PUT /invoices/{id}/e-invoice` now records a
   reference on draft and open invoices (record or correct, as before), and **once** on
   `partially_paid` and `paid` invoices that have none; with one recorded it answers 409
   `e_invoice_locked`. `cancelled` and `credited` stay locked. Status is checked before version.
   Without this an invoice paid before anyone recorded its IRN could never be sent.
7. **Obligation on later tickets.** The public share view (#222) and every portal read that serves
   a document must call `EInvoiceSendGate.documents_problem` / `shipment_problem` and withhold the
   gated CI at view time; a link made before the CI existed would otherwise expose it later.
8. **Reads cross the member's entity scope on purpose** (`entity_scope=False` in
   `repositories/e_invoice_send_gate.py`): a member limited to one legal entity must not send
   another entity's gated CI because the invoice is out of their sight. RLS keeps the reads inside
   the tenant, and another tenant's document is "missing" (422) before the gate runs.

## Consequences

- The refusal names the gated invoices (`invoices[]`, by ref) and the offending document ids as
  the caller sent them, so the screen can link to INV-02.
- Workspaces that never stated an in-scope answer are never gated (no fixture or seed states one).
- No route, schema, permission or migration changes; the existing routes gain a 409.
- Not re-checked at outbox dispatch: a recorded reference is never cleared, and every path above
  runs before anything is queued.
