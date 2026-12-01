# 0132 · Credit limits, exposure, and the credit check at order confirmation

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0023 (exact money), 0043/0044 (receivables, who sees amounts), 0077 §5 (approval
  limits), 0087 §3 (person-to-person sign-off), 0088 (sales-order machine)
- Screens: PTY-03e, PTY-11, SO-08

## Decision

1. **Limits** (`party_credit_limits`): per party, `source` `internal` or `credit_insurer` (with
   insurer name and policy reference), amount + currency, `valid_from`/`valid_to`, conditions.
   Live limits of the same party and source must not overlap in time (409
   `credit_limit_overlap`). `GET/POST /parties/{id}/credit-limits`, `GET/PATCH/DELETE
   …/{credit_limit_id}` (archive). A limit is `active`, `upcoming` or `expired` by its dates.
   The older single `parties.credit_limit_amount/currency` still counts as an internal limit
   while a party has no limit rows (no backfill, no second writer); the terms tab moves to the new
   resource.
2. **Exposure** (`GET /parties/{id}/exposure`), group-wide across entities, in the workspace base
   currency, exact (Decimal; one rounding per converted amount, ADR 0023):
   - *unpaid invoices*: outstanding amounts of the customer's open invoices;
   - *shipped, not invoiced*: shipments of the customer that have sailed (ops track sailed,
     arrived or delivered, not cancelled) with no live invoice, at the shipment's value (else the
     sum of its line values); a shipment with no value is listed as unvalued, never guessed;
   - *open orders*: confirmed and partly shipped orders (plus the order being confirmed) at their
     total less what is already invoiced or counted as shipped-not-invoiced for them, never below
     zero. So each amount is counted once. An order not fully priced yet (a CIF order without
     its freight) counts at the value of its priced lines, never at zero; the approval-limit
     check uses the same value.
   Every currency converts with the newest recorded rate within 30 days; amounts without a rate
   are listed in `unconverted`. Each active limit converts to base and reports headroom; the
   binding limit is the smallest. Status: `no_limit`, `within_limit`, `over_limit`, or `unknown`
   (something couldn't be converted). Amounts need `finance:read` or `approvals:decide`
   (receivable amounts stay hidden from viewers, ADR 0044).
3. **The check at confirmation.** Moving a sales order to `confirmed` (the only path into it)
   computes the exposure including that order. Within every active limit, no limit, or an
   inter-company customer (ADR 0130): it confirms as before. Over a limit, or `unknown` (safer for
   money): the order **stays where it was**, a pending credit hold is recorded
   (`sales_order_credit_holds`: amounts in base currency, the binding limit, a snapshot of the
   exposure, who asked), approvers are notified (`approval_waiting`), and the transition answers
   **202** with the order and its `credit_hold`. Nothing fails silently and nothing is confirmed
   without a decision. Asking again while a hold is pending refreshes its figures.
4. **The decision** (`POST /orders/sales-orders/{id}/credit-approval {decision, note}`), a
   person-to-person sign-off on the record like the margin approval (ADR 0087 §3), not an
   Approvals-queue item (nothing leaves the company):
   - needs `approvals:decide`; owners always may; anyone else needs an approval limit (their own,
     else their role's, ADR 0077 §5) of at least the order total, converted with the newest rate
     within 30 days (409 `fx_rate_missing`); none is 403 `no_approval_limit`, too small 403
     `above_approval_limit`;
   - four eyes: not the person who asked for the confirmation nor the order's creator (403
     `credit_self`), owners excepted;
   - `approve` recomputes the exposure (the hold records what was approved) and **confirms the
     order** in the same transaction (its normal transition, audit and `sales_order.confirmed`
     event); `reject` closes the hold and leaves the order unconfirmed (it can be cancelled, or
     asked again later). No pending hold: 409 `credit_not_requested`.
   - Events carry the order ref and the hold status, never amounts.
5. Limits are written with `finance:write`; reading limits and exposure needs `finance:read` or
   `approvals:decide`.

## Consequences

- Secured terms (LC, advance received) are not netted off exposure yet; credit insurance claims
  and netting belong to P1-W3 (risk-claims).
- The sales-order detail carries `credit_hold` (latest hold; amounts redacted for roles that may
  not see them).
