# P1-W1 · Sell extras: buyer PO vs quotation, samples, LC terms sheet, pack refund rates

Branch `feat/sell-extras` (P1-W1). Migration `0072` (down `0057`). ADRs 0136-0138. Build Map rows
63, 64, 127, 151. Screens SO-03, SO-02h, SMP-01..05, LC-07, LC-03c, QUO-03 (API_PLAN §5, §9).

## What gets built

| # | Endpoint | Screens | Notes |
|---|---|---|---|
| 1 | `GET /orders/quotations/{id}/incentive-rates` · cost sheet / calculator `incentives[].source: pack` | QUO-03 | Rates per line from pack data (code, date, destination), source, dates, verified; unverified applied only when confirmed. ADR 0138 |
| 2 | `POST/GET /orders/sales-orders/{id}/buyer-pos` · `GET/PATCH …/buyer-pos/{id}` · `POST …/{id}/decisions` · `POST …/buyer-pos/extract` | SO-03, SO-02h | Typed or AI-read (evidence) captures, deterministic comparison with severity, decisions in the order's history, confirmation gate. ADR 0136 |
| 3 | `/samples` CRUD-ish + `transitions`, `dispatch`, `feedback`, `convert-to-quotation` | SMP-01..05 | Courier + tracking, feedback reminder timer → task, cost visibility, conversion to a draft quotation. ADR 0137 |
| 4 | `GET/POST /orders/sales-orders/{id}/lc-terms-sheets` · `GET/PATCH …/{id}` · `POST …/{id}/mark-sent` · `GET /letters-of-credit/{id}/terms-sheet-comparison` | LC-07, LC-03c | Built from order + rule packs + UCP 600, generated through compose (`LC_TERMS`), deviations flagged in scrutiny. ADR 0137 |

## Tables (migration 0072)

`samples`, `sample_lines`, `buyer_purchase_orders`, `buyer_po_lines`, `buyer_po_differences`,
`lc_terms_sheets` — all forced RLS. Subject `sample` added to the live subject CHECKs (comments,
file links, interactions, outbound messages, message templates); `LC_TERMS` to the document-type
registry and the compose type CHECKs. Downgrade removes only these values (and rows needing them).

## Acceptance (AI off, over HTTP)

`tests/integration/e2e/test_sell_extras_acceptance.py`: enquiry → sample dispatched → feedback →
quotation from the sample with pack-rate costing (RoDTEP 1% from Appendix 4R, verified) → sent,
accepted → SO → buyer PO with a different quantity → confirmation refused → difference accepted
→ confirmed → LC terms sheet generated and sent → LC received with one deviation (14 instead of 21
presentation days) flagged in scrutiny. No `ai_runs`.

AI on: `tests/integration/sales/test_buyer_po_api.py::test_ai_reads_a_buyer_po_with_evidence_on_every_value`
reads a rendered PO PDF with the fake model through the real router: every value has its quote,
page 1 and a box; the run is in `ai_runs` with task and prompt version; unreviewed captures block
confirmation.
