# C5 close-out (B3B): money gaps

*Branch `feat/money-gaps`, migration `0062` (down `0057`), ADRs 0121–0123. Build Map rows 67, 135,
139, 171. CHECKLIST §4.5 (advance to supplier), §4.10 (advances received, ageing), §4.11 (FX),
§4.16 (owner view).*

## Scope

| # | What | Screens | ADR |
|---|---|---|---|
| 1 | Advances against orders: a receipt (or part of one) held for a sales order, optionally answering its proforma invoice; applied to the order's later commercial invoices (partial, many-to-many), each application undoable; release with a reason; the order's money view; ageing per buyer shows advances held and the net; a buyer's statement of account | RCP-02, RCP-03, SO-02f, AGE-01, PTY-03h | 0121 |
| 2 | Supplier advances and payments out (`/outgoing-payments`): drafted → recorded → cancelled (reason); linked to a purchase order (later a supplier bill); numbered; cost visibility (403 `costs_hidden`); record only, never pays | PO-05 | 0122 |
| 3 | Realised FX gain or loss per allocation: booked rate (invoice) vs realised rate (receipt), in base currency, with the rates and dates used; on the invoice, the receipt, and a period summary grouped by period, customer, shipment, invoice or receipt | INV-02, RCP-01, FX-01, PAY-01 | 0123 |
| 4 | Owner dashboard `GET /dashboards/owner`: order book, cash received this period and expected in 30 days, overdue by bucket, proceeds deadlines at risk, shipments at risk, approvals waiting, alerts with links; base currency with the rates listed; tenant time zone; a fixed number of queries | HOM-04 (new) | 0123 |

## Data (migration 0062)

- `order_advances` (new, RLS): payment, sales order, customer, optional proforma invoice, currency
  (the receipt's), amount, applied amount, received on, status `held | partially_applied | applied |
  released`, release who/when/why, version.
- `payment_allocations.advance_id`: an allocation drawn from an advance ("application").
- `invoices.booked_fx_rate`, `booked_fx_rate_date`, `booked_fx_rate_id`, `booked_fx_rate_source`,
  `booked_base_currency`: the rate the invoice was booked at, copied when it is issued.
- `outgoing_payments` (new, RLS) + numbering series `outgoing_payment` (`OP/{fy}/{seq:4}`).
- Subject kind `outgoing_payment` on comments, file links, interactions, outbound messages, message
  templates (the live CHECKs are extended; the downgrade removes only this value).

## Endpoints

| Method + path | Purpose |
|---|---|
| `POST /payments` (+ `sales_order_id`, `proforma_invoice_id`) | Record a receipt as an advance for an order in one call |
| `POST /payments/{id}/advances` | Hold (part of) a receipt as an advance for an order |
| `GET /advances` · `GET /advances/{id}` | Advances, filterable by order, customer, status |
| `POST /advances/{id}/apply` | Apply to commercial invoices of the order (partial, several) |
| `DELETE /advances/{id}/applications/{allocation_id}` | Undo one application |
| `POST /advances/{id}/release` | Undo the advance itself (nothing applied), with a reason |
| `GET /orders/sales-orders/{id}/money` | The order's money: invoiced, advances received/applied/remaining, receipts |
| `GET /parties/{id}/statement` | Statement of account per currency with running balance |
| `GET /payments/realised-fx` | Realised FX gain/loss summary |
| `GET/POST /outgoing-payments` · `GET/PATCH /outgoing-payments/{id}` · `POST …/{id}/transitions` | Payments out |
| `GET /dashboards/owner` | Owner dashboard |

Invoice and receipt details gain `realised_fx`; the ageing report gains `advances_held` and `net`
per currency and buyer; the payments summary gains `advances_held`.

## Tests

- Unit: realised FX arithmetic (parametrised Decimal edge cases: same currency, base-currency
  invoice, cross currency, inverse rates, bank conversion, rounding half-up per currency minor
  unit, JPY/KWD), advance balances and statuses, statement running balance, dashboard period and
  deadline helpers, schemas (no floats, exactly one target), endpoint behaviour via overrides.
- Integration (Docker): advances (hold, apply, partial, many-to-many, undo, release, PI settled and
  reopened, guards), outgoing payments (CRUD, transitions, If-Match, idempotency, cost visibility,
  PO guards), realised FX over HTTP, ageing/statement with advances, dashboard numbers and query
  count, RLS for both new tables, migration round trip (existing test).
- AI-off acceptance e2e: SO → advance received → invoice → advance applied → part receipt in
  another currency → realised FX correct → supplier advance against a PO → owner dashboard matches.

## Acceptance

`set -o pipefail; EXIMFLOW_REQUIRE_DOCKER=1 make check` green; `make api-coverage-check` clean.

## Evidence (2026-12-02)

- Unit: 85 cases (`tests/services/payments/test_realised_fx.py` 33, `tests/services/test_money_gaps_unit.py`
  36, `tests/api/test_money_gaps_endpoints.py` 16).
- Docker integration: 48 cases in `tests/integration/money/` (advances 16, payments out 9,
  realised FX 4, dashboard 7, RLS + CHECKs 10, migration 0062 composition 1) and the AI-off
  acceptance `tests/integration/e2e/test_money_gaps_acceptance.py`: all green.
- Regression of the money area on this branch (payments, C5/C6 and order-to-cash e2e, migrations
  round trip + `alembic check`, RLS on every table, list query counts): 222 passed.
- Owner dashboard: the same number of SQL statements for 1 and 5 customers' worth of orders,
  invoices, receipts and advances (asserted); wall-clock time is not asserted on the shared test
  machine.
- `make api-coverage-check`: ok (223 plan rows, 502 live routes).
