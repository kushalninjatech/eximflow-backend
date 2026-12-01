# 0041 · Required documents per shipment, the docs → customs guard, and cross-module flows

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0020 (guards), 0021, 0024, 0030, 0031, 0032 §Consequences, 0033

## Decision

1. **`shipment_doc_requirements`** is part of the shipment aggregate; only `ShipmentCoordinator`
   writes it (`app/services/shipments/requirements.py`). The rule-pack engine computes the list
   from shipment facts (direction, origin — the tenant's country for an export without one,
   `ZZ` for an import without one, never guessed —, destination, mode, Incoterm, payment method,
   LC link, packing, HS codes and product categories/flags of the cargo lines). It is recomputed
   on create and whenever a proposal changes one of those facts or the cargo, and on
   `POST /shipments/{id}/requirements/refresh` (after a rule pack is published). Same facts, same
   rows, same order (M4 acceptance). Rows that drop out are kept with `is_required = false`, so a
   waiver survives a flip-flop. Changes ride on the proposal's one event/audit entry
   (`required_documents: {added, removed}`).
2. **Status comes from the documents module**, computed live from the shipment's current
   documents (best of the type, newest on ties): none/not started/requested/rejected → `missing`,
   draft → `received`, in review/discrepancy → `in_review`, approved/issued/submitted/accepted →
   `approved`; a person's waiver (with a reason) → `waived`. Reads never write (ADR 0032); the
   stored status is refreshed on every applied proposal.
3. **Guard docs → customs**: every *mandatory* requirement needed by planning, booking or docs
   must be approved or waived (`missing: ["document:CI", ...]`, 409 `guard_failed`). Documents
   needed later (BL at sea) don't block customs. Waive/unwaive are proposals
   (`RequirementWaived` / `RequirementUnwaived`).
4. **Document review** (`POST /documents/{id}/review`, approve or reject with a reason) is the
   documents module's status change; internal, nothing leaves the company, so no approval.
5. **Ports**: POL/POD must be in the reference `ports` table (422 `port_unknown`), so every
   placed shipment has map coordinates where the reference has them.
6. **Shipment from a sales order** (`POST /sales-orders/{id}/shipments`): only confirmed or
   partly shipped orders; customer, Incoterm + place, payment method from the order; destination
   defaults to the customer's country; order lines become cargo lines (HS code from the product,
   value = printed line total, ADR 0023). Written through the coordinator.
7. **Document check of a shipment** (`POST /shipments/{id}/checks`): the field matrix is built
   from the current documents' extracted/confirmed fields (source = document type, `#n` for
   further documents of a type; table rows are left to the CheckGraph) plus master data (POL, POD,
   the cargo's HS code when there is one), then `CheckService.run`; the open blocking count goes to
   the coordinator as `RiskSignalsUpdated`. Discrepancies link to their subject document when it
   is the tenant's.
8. **Correction requests** (`POST /discrepancies/{id}/correction-request`) are drafted
   deterministically from the finding (copy templates, no model) and proposed through
   `ApprovalService` as Document check → `request_amendment`, subject the discrepancy; the
   recipient is a party + contacts chosen from master data.

## Consequences

- Shipments created before migration 0020 get their requirements on their first transition or
  waive (a write path).
- Tests that move a shipment to customs must approve or waive its documents.
