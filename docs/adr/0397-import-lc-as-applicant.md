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
our LC, discrepancies we accept or refuse and the maturity payable are the next ticket.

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
payable are the next ticket; bank application forms and SWIFT messaging are out of scope.

## Consequences

- Migration 0498 adds the columns with defaults (existing rows become `beneficiary`), extends the
  status CHECK and the approvals/autonomy-policy action CHECKs from their live values, and its
  downgrade refuses while any applicant LC exists.
- A finance member can run the import LC end to end without trade permissions; operations and sales
  members don't see applicant LCs unless their role also grants `finance:read`.
