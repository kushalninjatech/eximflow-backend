# 0397 · Import LCs: the same LC record, seen as the applicant

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0034 (MT700/MT707), 0099 (lifecycle, scrutiny, links, utilisation), 0139 (import
  purchase orders); hard rules 2 and 8
- Screens: LC-01 (list), LC-02 (new LC), LC-03 (record), "Import LC" mode · Build Map: BM-128

## Context

Every LC in EximFlow so far is an export LC we receive as beneficiary. Importers, and merchant
traders buying from a supplier, open LCs **as applicant**: they apply to their own bank for an LC
in favour of the supplier, the bank issues it, and from then on it is the same instrument (MT700
fields, amendments, scrutiny, utilisation) seen from the other side. Supplier presentations under
our LC, discrepancies we accept or refuse and the maturity payable are §9 (#350).

## Decision

### 1. One table, a `role`

`letters_of_credit.role` is `beneficiary` (every existing row; the default) or `applicant`. An
applicant LC links the import purchase order it pays for (`purchase_order_id`, a PO with
`trade_direction = import`) and the supplier it is in favour of (`beneficiary_party_id`, a party
with the `supplier` role). `sales_order_id` stays beneficiary-only. Both rules are CHECKs:

```
role = 'applicant'   OR (purchase_order_id IS NULL AND beneficiary_party_id IS NULL)
role = 'beneficiary' OR sales_order_id IS NULL
```

The MT700 parser is role-neutral: on an applicant LC field 50 is our company and field 59 the
supplier. No separate import-LC table: the same reads, amendments, scrutiny and utilisation work
for both roles.

### 2. The LC number arrives when the bank issues it

An application has no LC number yet: `lc_number` becomes nullable, and a CHECK keeps it required
for every beneficiary LC and for an applicant LC from `issued` on:

```
lc_number IS NOT NULL OR (role = 'applicant' AND status IN ('application_draft', 'applied', 'cancelled'))
```

The register and reads show `lc_number: null` until then. The two read paths that list LC numbers
for other modules (LCs linked to a sales order, the opening-balance import's duplicate check) skip
LCs without a number.

### 3. Applicant lifecycle (`app/rules/lc/lifecycle.py`, pure)

`check_transition(..., role=)` (default `beneficiary`, so every existing caller keeps its
behaviour) gains the applicant machine:

```
application_draft ──(approval)──▶ applied ──(lc_number + issue_date)──▶ issued
        ▲                            │
        └──── returned by the bank ──┘
issued · amendment_requested · utilized      move freely among themselves (as review states do)
end      closed · cancelled · expired        (same rules as ADR 0099 §3; expired → closed)
```

- `draft_received`, `received`, `under_review` and `accepted` are beneficiary-only; the three new
  statuses are applicant-only. A move into the other role's statuses is 409 `illegal_transition`.
- `applied → issued` needs the bank's LC number and issue date on the LC (set them with `PATCH`
  first): otherwise 409 `issue_details_required`.
- Cancelling an application (draft or applied) needs a reason, as every cancellation does. An
  application can't be closed or expire: it is cancelled.

### 4. Creating one

- `POST /letters-of-credit/from-purchase-order/{purchase_order_id}` (`finance:write`,
  `Idempotency-Key`) with `{expiry_date, expiry_place?, latest_shipment_date?}` pre-fills
  everything else: amount and currency (the PO total; an unpriced PO is 422
  `purchase_order_not_priced`), the beneficiary (59: the supplier's legal name and default
  address), the applicant (50: the PO's legal entity), goods (45A: one line per PO line plus the
  Incoterm), ports (44E/44F from the PO), latest shipment date (body, else the PO's cargo-ready
  date). A PO that isn't an import is 422 `purchase_order_not_import`; a cancelled PO is 409
  `purchase_order_cancelled`; an expiry date in the past is 422 `lc_dates`.
- `POST /letters-of-credit` takes `role: "applicant"` with `purchase_order_id` /
  `beneficiary_party_id` and the terms (or an MT700 copy); the LC number is then optional. The
  status of an applicant LC created there is always `application_draft`.
- `beneficiary_party_id` that isn't a supplier is 422 `beneficiary_not_supplier`.

### 5. Submitting is a never-automatic approval

Submitting the application commits the company's credit line with its bank. `POST …/transitions
{to: "applied"}` (with `If-Match`) doesn't move the LC: it proposes `submit_lc_application`
through `ApprovalService.propose` and answers 202 `{approval_id, status: "application_draft"}`.

- `submit_lc_application` is in `NEVER_AUTOMATIC` (no autonomy policy can make it automatic; the
  approvals and autonomy-policy CHECKs say so too), affects money (the LC amount, so approvers'
  limits apply), is a decision and is applied internally (no outbox item). It is proposed under
  the Collections automation (the finance automation; no AI is involved).
- The approval carries the LC version it was proposed at, and a dedupe key on (LC, version):
  resubmitting the same version returns the same approval. When approved, the registered applier
  moves the LC to `applied` (audited, `letter_of_credit.status_changed`) — refused with 409
  `application_changed` if the LC was edited or moved since, so a person never approves terms they
  didn't see. Rejecting leaves the LC in `application_draft`.

### 6. Permissions

Beneficiary LCs keep their permissions (`trade:read` / `trade:write`). Applicant LCs are finance
records: reading one needs `trade:read` and `finance:read`, every write (create, edit, transition,
scrutiny, amendments) needs `finance:write`. `PATCH`, transitions, amendments (add, accept,
reject) and `PUT …/scrutiny` accept either write permission at the route; the service then checks
the one the LC's role needs (403). `POST /letters-of-credit` needs `finance:write` when the body
says `role: "applicant"` and `trade:write` otherwise, decided at the route from the raw body so a
member without the right one is refused before the body is validated. The list
leaves applicant LCs out for members without `finance:read`; `?role=applicant` is 403 for them.

### 7. Reads

`LCRead` gains `role`, `purchase_order_id`, `purchase_order_ref`, `beneficiary_party_id` and
`beneficiary_party_name` (one lookup per page for refs and names). `GET /letters-of-credit?role=`
filters by role; without it both are listed.

### 8. Not in this decision

Links (`POST …/links`) stay beneficiary-only for now (422 `link_not_for_applicant`): linking import
shipments is a later ticket. Supplier presentations, discrepancy acceptance and the maturity
payable are §9 (#350); bank application forms and SWIFT messaging are out of scope.

### 9. Presentations received (#350)

Under an issued import LC the supplier presents documents through the banks; our bank notifies us,
lists any discrepancies and asks whether we waive them. One row per notice in
`lc_presentations_received` (migration 0614; entity-scoped, forced RLS). It is separate from
`bank_submissions`, which are presentations **we** make as beneficiary (ADR 0100). Discrepancies
are a jsonb list of `{code, description}`, not `bank_discrepancies` rows. No AI is involved: a
person types in the bank's notice.

```
received ──decide accept, no discrepancies──▶ accepted              (200, no approval)
received ──decide accept, discrepancies─────▶ under_review          (202 + approval_id)
under_review ──approval approved──▶ accepted   ·   ──approval rejected──▶ received
received ──decide refuse {reason}──▶ refused
accepted ──payable {due_date}──▶ payable ──linked payment recorded──▶ paid
payable | paid ──linked payment cancelled──▶ accepted (link cleared)
received | refused ──cancel {reason}──▶ cancelled
```

1. **Statuses** `received`, `under_review`, `accepted`, `refused`, `payable`, `paid`,
   `cancelled`. `decide` only from `received` (409 `presentation_not_decidable`, also in
   `under_review`: reject the approval first). `PATCH` only in `received` (409
   `presentation_locked`), so an approver always sees the terms that will apply. `cancel` from
   `received` or `refused` with a reason (409 `presentation_not_cancellable`): once accepted,
   payment is committed.
2. **The LC owner** is the LC's `created_by` (the LC has no owner column).
3. **Decision deadline.** `decision_due_on` is optional and is the date the bank stated; it is
   never computed. When set, a `lc_presentation_received.decision_due` timer is due at 09:00
   workspace time one business day before it (the workspace country's E06 calendar), or now if
   that moment has passed; `PATCH` moves it (same dedupe key). When it fires on an undecided
   presentation it creates a task on the LC for the LC's creator (due 09:00 on the bank's date),
   appends `task.created` (so the existing `task_assigned` notification fires) and
   `lc_presentation_received.decision_due`.
4. **Currency** equals the LC's (utilisation sums in the LC currency): 422
   `presentation_currency_mismatch`. `amount > 0`.
5. **Reference** (the bank's bill reference) is unique per LC among non-cancelled rows: 409
   `presentation_reference_taken`.
6. **Payable** `{due_date}` (422 `due_date_required`), only from `accepted` (409
   `presentation_not_payable`), and the LC must name its supplier (422 `supplier_required`). It
   drafts the payment through `OutgoingPaymentService.create` (ADR 0122) in the same transaction
   and links it; that service's errors (`costs_hidden`, `exceeds_purchase_order`, `payee_role`,
   `amount_precision`, …) propagate unchanged and nothing is written.
7. **Paid and reverted** by an in-transaction event hook (ADR 0076) on `outgoing_payment.recorded`
   (`payable → paid`) and `outgoing_payment.cancelled` (`payable | paid → accepted`, link and due
   date cleared). Payment logic is never duplicated; a failing hook never fails the payment.
8. **Utilisation.** `LCTradeRepository.totals` adds one aggregate over presentations per page:
   drawn = `accepted`, `payable`, `paid`; settled = `paid`. Beneficiary LCs have no rows, so their
   figures can't change; `app/rules/lc/utilisation.py` is unchanged.
9. **Events** `lc_presentation_received.created|updated|decided|payable|paid|reverted|cancelled`
   and `.decision_due` carry references and statuses, never amounts (ADR 0025 §5).
10. **Approval.** Accepting discrepant documents commits payment: `accept_lc_discrepancies` is
    never automatic, affects money (approvers' limits apply), is a decision applied internally,
    proposed under the Collections automation with a dedupe key on (presentation, version). The
    applier moves `under_review → accepted` only at the version and approval the proposal named
    (409 `presentation_changed`); a rejection moves it back to `received`.
11. **Permissions.** `finance:read` for reads, `finance:write` for writes, at the route. Another
    workspace's LC or presentation is 404. Creating needs an applicant LC in `issued`,
    `amendment_requested` or `utilized` (409 `lc_not_applicant_or_not_open`); later writes don't
    re-check the LC status (a payable may be set after the LC closes).
12. **Migration downgrade** refuses while presentations or `accept_lc_discrepancies` approvals
    exist (no silent data loss); otherwise it drops exactly what it added.

**Regulatory basis.** UCP 600 (ICC Publication No. 600, 2007 revision) art. 14(b) gives the
issuing bank a maximum of five banking days following the day of presentation to determine
whether a presentation complies; art. 16(b) lets it approach the applicant for a waiver of the
discrepancies but says this does not extend that period; art. 16(c)–(d) require a single refusal
notice stating each discrepancy, given by the close of the fifth banking day. So the bank's
deadline to us is shorter than five banking days and only the bank knows it, which is why the date
is never computed. Source: ICC Uniform Customs and Practice for Documentary Credits, UCP 600,
arts. 14(b), 16(b)–(d), accessed 2026-12-09. TODO(verify): the waiver period and refusal-notice
rules against the ICC text held by the bank.

## Consequences

- Migration 0498 adds the columns with defaults (existing rows become `beneficiary`), extends the
  status CHECK and the approvals/autonomy-policy action CHECKs from their live values, and its
  downgrade refuses while any applicant LC exists.
- A finance member can run the import LC end to end without trade permissions; operations and sales
  members don't see applicant LCs unless their role also grants `finance:read`.
