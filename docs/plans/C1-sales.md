# C1 · Sales: pipeline, costing, quotation versions and approvals, order amendments, documents

Branch `feat/sales` (Build 2). Migration `0051` (down `0040`). ADRs 0086–0089. Screens SAL-01,
ENQ-01–04, QUO-01–09, SO-01/02/04/05, SO-02b/c/g, PI-01, PO-01–04 (API_PLAN §5 and the
`/orders/purchase-orders` row of §6; checklist §4.4 and the C1 parts of §4.5).

Builds on the M8 orders module (ADRs 0023–0025), the record framework (0074–0076), approval
limits (0077), compose (0052–0053) and the rule-pack engine (0032). AI stays out: every path here
is manual; no model is called.

## What gets built

| # | Endpoint | Screens | Notes |
|---|---|---|---|
| 1 | `GET /orders/pipeline` | SAL-01 | Enquiries, quotations, orders by stage: count, value per currency and in the base currency with the FX rate used (tenant `fx_rates`, read only). ADR 0089 |
| 2 | `DELETE /orders/{requirements,quotations,sales-orders,purchase-orders}/{id}` | ENQ/QUO/SO/PO | Archive drafts (`archived_at`); 409 `not_a_draft` further along (cancel via transitions), 409 `has_dependents`, archived records refuse writes (409 `subject_archived`). ADR 0089 |
| 3 | `GET/PUT /orders/quotations/{id}/cost-sheet` · `POST /costing/calculate` | QUO-03 | Pure Incoterms 2020 ladder EXW→DDP + reverse calculation from a target price; FX; export incentives validated against the country pack; Decimal throughout; optional "apply to quotation". ADR 0086 |
| 4 | `GET /orders/quotations/{id}/versions` · `POST …/margin-approval` · `POST …/responses` | QUO-05/07/08 | Supersedes chain with revision reasons; margin-floor gate on send and accept, request/approve/reject role-checked against approval limits; buyer response per line (accept, reject, counter). ADR 0087 |
| 5 | `POST /orders/sales-orders/{id}/amend` · `GET …/versions` · `POST …/lines/{line_id}/cancel` · `GET …/fulfilment` · `GET …/requirements` | SO-04/05, SO-02b/c/g | Versioned amendments with field-level diffs; cancel / short-close; ordered-shipped-balance from shipment lines; required documents from the rule-pack engine. ADR 0088 |
| 6 | `POST …/issue-proforma` (change) · `POST /documents/generate {type: QUOTATION / SUPPLIER_PO}` · `PATCH /orders/purchase-orders/{id}` (`acknowledged_on`, `cargo_ready_date`) | PI-01/02, QUO-04, PO-03/04 | The PI, quotation and supplier PO are generated documents through compose (no per-resource PDF route). ADR 0089 |

Not here: price-list lookup (products-pricing), quotation diff (P1), credit check (P1), sending
documents (documents-messages: `POST /messages`).

## Tables (migration 0051)

- `requirements`, `quotations`, `sales_orders`, `purchase_orders`: `archived_at`.
- `quotations`: `revision_reason`, margin approval (`margin_approval_status`, `_pct`, `_note`,
  `_by`, `_at`).
- `quotation_cost_sheets` (one per quotation; inputs as JSON, result snapshot, `version`).
- `quotation_responses` + `quotation_response_lines` (buyer responses, per line).
- `sales_orders.amendment_no`; `sales_order_lines.cancelled_qty`; `sales_order_versions`
  (snapshot + diff + reason per amendment); `sales_order_line_cancellations`.
- `purchase_orders.acknowledged_on`.
- Compose: document types `QUOTATION` and `SUPPLIER_PO` (global registry rows),
  `documents.quotation_id`, `generated_documents.quotation_id/purchase_order_id`, the type and
  subject CHECKs.

Every new tenant table: forced RLS (`tenant_rls_sql`), covered by `test_rls_all_tables.py` plus
an explicit isolation test.

## Order of work

1. Pure costing engine + unit tests (test-first), stateless `POST /costing/calculate`.
2. Migration + models; archive (DELETE) on the four records; lists hide archived.
3. Pipeline. 4. Cost sheets. 5. Versions, margin approval, buyer responses.
6. Amend, versions, line cancel, fulfilment, requirements. 7. Compose types, PI on issue, PO
   acknowledgement. 8. API plan + coverage, the C1 acceptance e2e, the gate.

## Acceptance (C1 exit, AI off, over HTTP)

`tests/integration/e2e/test_c1_sales_acceptance.py`: enquiry → cost sheet → quotation + its
document → revise once (v2) → margin below floor blocked until approved → accept → sales order →
amend once with a reason → issue proforma (PI number + PI document) → supplier PO from the SO →
PO document → acknowledged + cargo-ready; fulfilment shows the balance. Asserts no AI run is
written.
