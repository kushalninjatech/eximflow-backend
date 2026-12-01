# 0087 · Quotation versions, margin approval and buyer responses

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0024 (status machines), 0025 (cost visibility), 0077 §5 (approval limits)
- Screens: QUO-05, QUO-07, QUO-08

## Decision

1. **Versions** (`GET /orders/quotations/{id}/versions`): every revision of the quotation's
   `ref` (the supersedes chain), oldest first, with status, reason, validity, total and (for
   cost roles) margin. `POST …/revise` takes an optional `{reason, response_id}`; the reason is
   stored on the new revision (`revision_reason`), and `response_id` starts the revision from
   the buyer's counter-offer (countered prices and quantities, by line number). The diff view is
   P1.
2. **The margin gate.** A quotation whose known margin is below the workspace floor
   (`approval_limit_settings.margin_floor_pct`) can't be **sent or accepted** (409
   `below_margin_floor`) until its margin is approved. An approval covers the margin it approved
   (`margin_approval_pct`): an edit, a cost-sheet apply or a revision that lowers the margin
   below it clears the approval; a new revision starts without one. An unknown margin (a line
   without cost) isn't gated, as before (ADR 0077 §5 "known margin").
3. **`POST …/margin-approval {decision, note}`** on draft or sent quotations:
   - `requested` (needs `trade:write`): only while below the floor and not approved; approvers
     (members with `approvals:decide`) get an "approval waiting" notification (ADR 0076 rule
     `quotation.margin_approval_requested`).
   - `approved` / `rejected` (needs `approvals:decide`): owners always may. Anyone else needs an
     approval limit — their own (`memberships.approval_limit_*`), else their role's from the
     approval-limit settings — at least the quotation's total, converted with the newest recorded
     rate within 30 days when the currencies differ (no rate: 409 `fx_rate_missing`); no limit
     is 403 `margin_no_limit`, a smaller one 403 `above_approval_limit`. Four eyes: a non-owner
     can't approve or reject a quotation they created or whose approval they requested (403
     `margin_self`). Rejecting needs a pending request; approving doesn't (an approver may act
     directly).
   This is a person-to-person sign-off on the record, not an Approvals-queue item: the Approvals
   queue is for actions AI proposes and for things leaving the company (CORE_PRODUCT_CHECKLIST
   §2.4); the quotation still goes out through the messaging flow.
4. **Events never carry margins** (ADR 0025): `quotation.margin_approval_*` carry the ref,
   revision and status only; the audit entry records the status change and the note.
5. **Buyer responses** (`POST …/responses`, QUO-08): on a sent quotation, per line `accepted`,
   `rejected` or `counter` (a price and/or a quantity), with channel, time and note
   (`quotation_responses` + `quotation_response_lines`). The overall outcome is derived
   (accepted / rejected / countered / mixed). Recording a response is a fact: it moves no
   status; the person then accepts, rejects or revises (from the counter-offer). Responses are
   listed on the quotation detail.

## Consequences

- Approval limits are enforced for the first time (margins); payments will use the same
  effective-limit rule.
- A sales person with `approvals:decide` still can't approve their own quotation unless they
  are an owner.
