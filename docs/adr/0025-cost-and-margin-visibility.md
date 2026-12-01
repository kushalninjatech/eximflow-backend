# 0025 · Who sees supplier costs and margins

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0009 (RBAC), BUILD_PROMPT §5

## Context

Traders guard two numbers: what they pay suppliers and their margin. Who the supplier is matters
as much (back-to-back trading). The viewer role exists for people who follow orders but shouldn't
see the economics.

## Decision

1. Reading orders needs `trade:read`; writing needs `trade:write`.
2. **Prices to customers** (quotation, sales order and PI amounts) are visible to every reader.
3. **Costs** are visible only with `finance:read` **or** `trade:write`
   (`app/core/permissions.can_see_costs`): owner, admin, ops, finance. For everyone else the API
   returns `null` with `costs_visible: false` for:
   - quotation / sales order lines: `unit_cost`, `cost_source`, `cost_source_ref`, `supplier_id`;
   - quotation / sales order headers: `cost_total`, `margin_amount`, `margin_pct`;
   - sales order detail: the supplier of each linked purchase order;
   - purchase orders: every amount (unit prices, line amounts, charges, totals) — a PO's prices are
     our costs — and board value sums for purchase orders (counts stay).
4. Redaction happens once, in the service read builders, based on a flag set in `api/deps.py` from
   the caller's permissions; repositories and the database are unaware of it.
5. Domain events (readable through the activity feed) never carry costs or margins. Audit entries
   may (they need `audit:read`, which viewers lack).

## Consequences

- A user who can write trade data can always see costs (they enter them). Splitting "trade write
  without costs" would need a new permission.
- Idempotent replays are only possible for writers, so a stored response with costs is never
  replayed to someone who can't see them.
