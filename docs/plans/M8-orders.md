# M8 (part 1) · Orders: requirements → quotations → sales orders / PIs → purchase orders

Scope of this branch (`feat/orders`): the data model, deterministic pricing and the API. The AI
`RequirementGraph` (extraction, catalogue matching, clarifying questions) comes in a later wave and
fills `requirements.analysis` / `requirement_lines.analysis`.

- Tables (migration 0011): requirements, requirement_lines, quotations, quotation_lines,
  sales_orders, sales_order_lines, purchase_orders, purchase_order_lines (forced RLS).
- Pricing: `app/services/pricing.py` (ADR 0023). Status machines: `app/services/order_states.py`
  (ADR 0024). Cost visibility: ADR 0025.
- API under `/api/v1/orders/{requirements,quotations,sales-orders,purchase-orders}` with list/board,
  detail, create, PATCH (If-Match), transitions, `quotation-draft`, `revise`, `accept`, `reject`,
  `proforma`, `purchase-orders`.

Acceptance ("quotation arithmetic exact"): `tests/services/test_pricing.py` (every Incoterm ×
9 currencies × 3 discount kinds, 300 seeded property cases: totals == sum of printed parts, bounded
rounding drift, no floats) and the end-to-end flow in `tests/integration/test_orders_api.py`.

Open: timer dispatcher hook for `quotation.expire`; FX for costs in another currency; the AI
analysis graph; PI document rendering (ComposeGraph).
