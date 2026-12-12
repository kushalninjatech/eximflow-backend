# 0375 · Realisation requests: extension, write-off and reduction, recorded through the pack

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0045 (realisation via packs), 0102 (credit notes), 0104 (e-BRC matching), 0105
  (pack parameters with sources), 0127 (verify register), 0130 (legal entities); hard rules 2, 8
  and 9
- Screens: RLS-05 · Build Map: BM-150 · Ticket: #283 (with the orchestrator's amendment, option A)

## Context

When an export's proceeds won't arrive within the pack's realisation period, the exporter asks its
bank for more time (an extension), or to write off or reduce what is still to be received (buyer
insolvency, a quality claim, a short payment). There was nowhere to record these requests.

A realisation record (ADR 0045) follows money that *was* received through the pack's stages; what
is still unpaid lives on the invoice (`outstanding_amount`, ADR 0043/0102). The ticket first aimed
requests at realisation records, but a record can't express a partial write-off of money that
never arrived without a schema change outside the ticket. The orchestrator chose option A: requests
target invoices; realisation records are optional references.

## Decision

1. **Pack-driven.** `RealisationScheme.requests` holds one `RealisationRequestRule` per kind
   (`extension`, `write_off`, `reduction`): who decides (`authority`), effective-dated `limits`
   (`RequestLimit`: key, label, measure, value, currency for money limits, sources, access date,
   `verified`, a `verify` note), `required_documents`, a `letter_template` key, notes, sources and
   access date. A pack without a rule for the kind refuses the request: 409
   `request_not_in_pack` (no generic fallback). Measures: whole months of extension past the
   current deadline, the amount as a percentage of the invoices' value, each invoice's value
   (converted at its booked rate when the limit is in another currency), and the amount.
2. **Limits are advisory.** A request above a limit is recorded with a warning
   `{"code": "above_pack_limit", "limit", "label", "limit_value", "unit", "actual", "invoice_ref",
   "sources", "accessed_on", "verified", "message"}`; one that can't be compared (no rate to the
   limit's currency, no known deadline) gets `limit_not_checked`. The bank decides; we inform.
   Warnings are recomputed when the date or amount changes.
3. **India** (FEMA 23(R)/2026-RB, the Foreign Exchange Management (Export and Import of Goods and
   Services) Regulations 2026, in force from 01-10-2026, amended up to 02-11-2026; read on
   rbi.org.in on 2026-12-03, every datum `verified=False` with a register entry):
   - extension: the AD bank may allow it on the exporter's request citing reasons (Reg 5(1), last
     proviso); no maximum is stated, so none is carried;
   - reduction: the AD bank may allow a reduced realisation for under- or non-realisation on the
     exporter's request citing reasons (Reg 6); no percentage is stated;
   - write-off: the 2026 regulations have no separate provision; it is non-realisation under Reg 6;
     the superseded Master Direction's write-off percentages are not carried;
   - one limit for write-off and reduction: up to ₹10 lakh (or the foreign-currency equivalent) per
     shipping bill or invoice the exporter's declaration suffices (Reg 6 proviso); above it the
     request carries `above_pack_limit`.
   Other packs have no rules yet (E07 pack tickets add them with this framework).
4. **Requests target invoices.** `invoice_ids` (at least one, all in this workspace, open
   (`open`/`partially_paid`) exports the pack tracks realisation for, one currency, one legal
   entity, else 422 `invoice_not_found` / `invoice_not_open` / `invoice_not_tracked` /
   `mixed_currency` / `mixed_entity`).
   `realisation_ids` are optional references: open (422 `realisation_not_open`), the workspace's
   pack (422 `realisation_other_pack`), of one of the invoices (422 `realisation_other_invoice`).
   An invoice or record already in a draft or sent request of the same kind is 409
   `request_exists`. The request stores `outstanding` = Σ invoice outstanding at creation; each
   invoice row keeps its own (`realisation_request_invoices`), in allocation order: oldest invoice
   first, then by number.
5. **Kinds.** An extension needs `requested_date` later than every current deadline it moves (each
   linked record's deadline and each invoice's deadline by the pack's period; 422
   `requested_date_required` / `requested_date_not_later`). A write-off or reduction needs `amount`
   (422 `amount_required`) in the currency's minor units (422 `amount_precision`), at most what the
   invoices still owe (422 `amount_exceeds_outstanding`). Fields of the other kind are 422
   `field_not_for_kind`.
6. **Lifecycle.** `draft → sent` (manual for now) `→ approved | rejected`; `draft | sent →
   withdrawn`; anything else 409 `invalid_transition`. Decided and withdrawn requests refuse edits
   (409 `request_closed`). The status is checked before the version (an old ETag still gets the
   409). `approved` needs `bank_reference` (422 `bank_reference_required`); `decided_on` defaults
   to today, goes only with a decision (422 `decided_on_without_decision`) and can't be after
   today (422 `decided_on_in_future`: it dates the credit notes). It may be before the request was
   raised, which is often recorded after the bank answered. The approving write
   may change the date or amount at the same time (the bank granted less).
7. **Effects of an approval.**
   - Extension: the request stores `extended_deadline`; each linked **open** realisation record
     gets `deadline = requested_date` and a timeline entry `extension_approved` (bank reference,
     decision date, old and new deadline), audited, event `realisation.extension_approved`
     (`RealisationService.apply_extension`). Complete or cancelled records keep theirs.
   - Write-off / reduction: the approved amount is allocated over the invoices in order, never more
     than each still owes, and booked as one internal credit note per invoice through the existing
     invoice-note service (`InvoiceLifecycleService.create_note`, ADR 0102), reason "Write-off (or
     Reduction) approved by <authority> ref <bank reference> (<request ref>)". The invoice's
     `outstanding_is_balance` CHECK does the arithmetic; no invoice column is added. The note is
     linked on the request's invoice row (`credit_note_id`, `credited_amount`). If the invoices now
     owe less than the amount (a payment arrived meanwhile), approval is 409
     `amount_exceeds_outstanding`.
   - Rejected and withdrawn change nothing.
   Realisation records are never touched by a write-off or reduction, so e-BRC matching of what
   was received (ADR 0104) is unchanged.
8. **Record only.** Nothing is sent: no approval, no outbox item. The credit notes are not sent to
   the buyer (the note service sends nothing). `letter_document_id` and `approval_id` are for the
   letter ticket, which adds the letter to the bank through an approval.
9. **Contract.** Tables `realisation_requests` (VersionMixin, AuditMixin, archive column),
   `realisation_request_invoices`, `realisation_request_links`, all tenant data under forced RLS
   (migration 0464). `realisation_requests` is a transactional header, so it carries `entity_id`
   (ADR 0130): its invoices' entity, given by the service (the `set_entity_id` trigger fills a
   missing one from the caller's entity, else the default); its invoice and link rows follow it.
   A member limited to some entities sees and changes only their requests (the ORM filter), and
   the numbering uses the entity's own `realisation_request` series when it has one. `GET/POST /realisation-requests` (`Idempotency-Key` on POST), `GET/PATCH
   /realisation-requests/{id}` (`If-Match` on PATCH); `finance:read` / `finance:write`. Reads add
   `entity_id`, `invoice_ids`, `invoices` (with credit notes), `outstanding`,
   `extended_deadline`, `decision_note`, `authority`, `credit_note_ids` and `updated_at` to the
   ticket's fields.
   `GET /country-packs/{code}` shows the rules under `realisation.requests`. Numbering series
   `realisation_request` → `RRQ/{fy}/{seq:4}`. Events `realisation_request.created`, `.updated`,
   `.sent`, `.approved`, `.rejected`, `.withdrawn`.

## Dropped from the ticket

- **Re-arming deadline timers.** No timer kind watches realisation deadlines today, and
  realisation-due alerts belong to E06 (the compliance calendar reads `deadline`). Moving the
  record's `deadline` is what E06 will read.

## Consequences

- A record with an `extension_approved` entry counts as "in progress" for undoing its payment
  allocation (ADR 0102 §4 checks the timeline length), so undoing that allocation is refused
  (409 `realisation_in_progress`) once the bank granted an extension on it.
- A payment matched after an approved extension starts a record with the pack's deadline, not the
  extended one; E06 or a later ticket can apply the request's `extended_deadline` there.
- The write-off notes reach the accounting sync like any credit note (Tally, ADR 0116) when it is
  on: they are the company's own books, not a message to the buyer.

## Amendment: the letter to the bank and sending it (#291)

- **The letter is a compose document.** `REALISATION_REQUEST` ("Letter to the bank: realisation
  request") is generated from the request through the one document engine (only
  through `POST /realisation-requests/{realisation_request_id}/letter`, which also stores
  `letter_document_id`; the generic compose route refuses the type). Migration 0465 adds the nullable subject column
  `generated_documents.realisation_request_id` (CASCADE, indexed), widens the `has_subject` CHECK
  from its live definition, and adds the type to the shared `document_type_code` CHECK lists and
  the `document_types` registry. The five existing subjects are untouched. The letter has its own
  lineage (like a certificate of analysis): a redraft is a new version with the same number
  (`RRL/{fy}/{seq:4}`). It prints our company on the letterhead, the shipping bills and invoices
  (ref, date, currency, amount, outstanding), the reason, what is asked (new date, or the amount
  exactly as the request holds it, formatted by the compose money formatter), and the pack rule's
  `required_documents` as the enclosure list. The subject line names the kind and the bills. The
  wording is the English catalog (`rrq`); the rule's `letter_template` key is recorded in the
  snapshot.
- **Drafting** needs a draft request (409 `request_not_draft`). The letter is finalised like any
  generated document (Approvals or `POST /documents/{id}/finalize`).
- **Sending.** `POST /realisation-requests/{realisation_request_id}/send` (If-Match, `finance:write`) with
  `{bank_party_id, contact_ids, message}` calls `ApprovalService.propose` (`document_drafting`,
  `send_document`, email) with the finalised letter attached and the request as the approval
  subject (`realisation_request`); it answers 202 with `approval_id`. Nothing is in the outbox
  until the approval is approved. Refused: 409 `letter_missing`, `letter_not_final`,
  `request_not_draft`; 422 `bank_party_role` (the party lacks the `bank` role) and
  `bank_party_not_found`. A request with a pending approval is not asked twice, and one whose approval is approved but not yet delivered answers 409 `send_in_progress`. `POST /documents/generate` refuses the type (422 `use_letter_endpoint`). A rejected or
  expired approval leaves the request a draft and it can be sent again. The message payload is the
  approvals `MessagePayload` (subject, body, attachments), not `{document_id, request_id}`: the
  document is the attachment and the request is the approval's subject.
- **`sent` on delivery.** `mark_request_sent` is registered in `default_sent_hooks()` for the
  subject type `realisation_request` (ADR 0750): inside the delivery's transaction the draft
  request becomes `sent`, with an audit row and the event `realisation_request.sent`. It is
  idempotent and ignores an approval that is not the request's current one. A hand-made `PATCH
  status=sent` (record only) is kept.

## Proceeds countdown per shipping bill (#865)

- **Read model, no writes.** `GET /export-proceeds` (`finance:read`, RLS-01) lists every open
  live export shipping bill of the workspace's country (`customs_declarations` export, filed /
  cleared / completed, numbered); `GET /export-proceeds/{declaration_id}` returns one, open or
  closed (404 `shipping_bill_not_found` otherwise). Its invoices are the live export commercial
  invoices of the bill's shipment; with more than one live bill on a shipment each row shows them
  (`shared_shipment`); `totals` count each invoice once. A bill is closed when it
  has an invoice, nothing is outstanding and every non-cancelled realisation record is complete.
- **Chain from the pack.** Steps are `shipping_bill`, `invoice`, then the scheme's stage codes and
  labels (`done | partial | missing | not_yet`). A live IRM allocation to the invoice or the bill
  counts as stage index 1 when the pack has a remittance scheme and at least two stages: mapping an
  IRM doesn't move the record's stage, and the countdown must not call mapped money unproved.
- **Due date.** Per invoice: the latest approved extension, else the earliest open record
  deadline, else issue date + the pack's period (`fallback_due_date` in
  `app/services/export_proceeds_rules.py`, the one place #823 changes). An open row takes the
  earliest of its invoices with money still to receive; a closed row keeps its last (latest)
  one; `due_date_basis` says where it came from.
- **Money received is not overdue** (orchestrator, 2026-12-11). An invoice whose money is fully
  received leaves the row's due date and outstanding money even while its bank advice or
  certificate is pending: that step shows as pending, and a row with nothing outstanding is `ok`.
- **Totals** count each invoice once by id over the rows the filters keep, so a shared
  shipment's money is counted once whichever of its bills a filter shows.
- **Bands.** `band_for` uses the alerts window (`PROCEEDS_NEAR_DAYS`): `ok` (> 30 days),
  `due_soon` (0-30), `overdue` (< 0), `caution` (overdue by more than the pack's
  `CautionRule.after_days_overdue`), `no_due_date`. India carries no number (no official source
  states one; register `IN-CAUTION-LIST`), so it never shows `caution`.
- **Drafts, not requests.** For an open row due soon or overdue with money outstanding, the row
  carries `request_drafts`: per currency (and legal entity), one extension and one write-off body
  that `POST /realisation-requests` accepts unchanged, unless a live request of that kind already
  covers one of the invoices. Drafts are grouped by currency and legal entity (a request never
  spans two). The extension asks for 90 days after the latest current deadline of its invoices
  and records, or after today if later (a starting value the person edits; the request service
  refuses a date not after the current deadline). Nothing is created until a person posts it.
- **Bank.** `RealisationScheme.declaration_bank_field` names the declaration field that identifies
  the bank (IN: `ad_code`); the core never reads it by name.

### Bank confirmation (#884)

The countdown infers a bill's state from our own records; the bank's view (IN: EDPMS at the AD
bank) is what counts for the caution list, and there is no API or common statement format for it.
A person records it per shipping bill in `proceeds_bank_confirmations` (migration 0885, forced RLS,
entity of the declaration): `bank_status` `open` / `closed`, the date they checked (not after the
workspace's today) and a note. One current confirmation per bill, versioned: `PUT
/export-proceeds/{declaration_id}/bank-confirmation` creates it (201) or replaces it with
`If-Match` (200); the same body writes nothing; history is the audit log (from/to), and each write
emits `export_proceeds.bank_confirmed`. Never deleted. The write follows the detail route's 404
rule. Rows gain `bank_confirmation` and `differs_from_records` (a confirmation exists and its
`open` disagrees with `row.open`), loaded in one batched statement. A bill our records close but
the bank still shows open stays listed (`open: false`, `next_action: none`, counted in `totals`);
`?differs=true|false` filters on the flag. Pack-neutral names; the IN words come from the
frontend's pack labels. Uploading the bank's statement waits for a customer sample.

### Caution alert (#885)

The alerts feed raises `proceeds_caution_risk` per open shipping bill with money outstanding, from
the countdown's own rows (`ExportProceedsService.all_open_rows`) and one pure rule,
`caution_risk` in `app/services/export_proceeds_rules.py`. Two pack limits on `CautionRule`: the
caution list (`after_days_overdue`; `caution` band is critical, within 30 days of it a warning)
and the regulator's restriction on further exports (`restriction_after_months` +
`restriction_label`; within 30 days of `add_months(due_date, months)` a warning, past it
critical). Each limit is checked on its own; the more severe wins, a tie goes to the caution list.
India carries the restriction (12 months, FEMA 23(R)/2026-RB Reg 13, register
`IN-UNREALISED-RESTRICTION`) and still no caution-list number. The alert's subject is the
customs declaration, `due_on` the limit date, the link the countdown drawer; `finance:read` sees
it, `finance:write` snoozes or assigns it; read-only. Migration 0886 adds the kind to the
`alert_states` CHECK. Money at risk does not map this kind yet (follow-up).
