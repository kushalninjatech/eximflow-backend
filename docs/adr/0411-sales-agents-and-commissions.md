# 0411 · Sales representatives and commission agreements: the contract an order points at

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0025 (cost and margin visibility), 0145 (one field-visibility policy), 0110 (cost
  columns by role), 0074 (archive, not delete), 0075 (subjects); hard rules 7 and 8
- Screens: PTY-03l (party "Commission" tab, new), SO-02a (order "Agent" field) · Build Map: BM-43
- Issue: #255 (wave 0 of E11); the commissions-payable ticket (BM-144) builds on it

## Context

Many exporters sell through overseas representatives who earn a commission on the orders they
bring. Nothing in the product knew about them: `PartyRole` had no such role, and an order had no
place to say who brought it or under which terms. The payable side (accruing commission when it is
earned, paying it, the representative's statement) needs a stable contract to read: who the
representative is, which agreement applies to an order, and what the agreement says.

## Decision

1. **The role.** `PartyRole.AGENT = "agent"`. Migration 0525 reads the live `ck_parties_roles_valid`
   values from the catalog and adds `agent` (and does the same for
   `ck_document_types_default_issuer_role_valid`, which is generated from the same enum, so model
   and database agree); the downgrade removes only `agent` (a party left without a role becomes
   `other`). User-facing text never says "agent" (hard rule 7): the role reads **"Sales
   representative"** in copy; the API value stays `agent`.

2. **The agreement** (`commission_agreements`, tenant data, forced RLS, versioned, archived not
   deleted): the representative (`agent_id`, a live party with the role, else 422
   `party_role_mismatch`; a missing party 422 `agent_not_found`), a name, a scope —
   `scope_buyer_ids` (live customers, else 422 `scope_buyer_invalid`) and `scope_countries`
   (ISO 3166, normalised to alpha-2, else 422 `scope_country_invalid`), empty meaning all — the
   basis `fob_value | invoice_value | fixed_per_unit | fixed_per_order`, a rate (`rate_pct`,
   percent, 4 dp, 0 < rate ≤ 100) for the value bases or an amount + currency for the fixed bases
   (anything else 422 `basis_fields_invalid`; a CHECK enforces the same), `earned_on`
   (`invoice_finalised | payment_received`, default `payment_received`), `valid_from`/`valid_to`
   (inclusive; `valid_to` before `valid_from` 422 `agreement_dates`) and a status
   `active | suspended | ended`. A per-order amount must fit its currency's minor unit
   (`amount_precision`); a per-unit amount may carry 4 decimals (0.0150 USD per kg is normal).
   Changing the basis between a rate and a fixed amount drops the old kind's terms unless the
   request sends them again. On PATCH, `scope_buyer_ids` / `scope_countries` take a list (`[]`
   covers everyone); `null` is a 422, never "keep" or "all". A fixed amount must be more than 0
   (`basis_fields_invalid`). The representative of an agreement can't change: add another one.
   Agreements are master data: `master:read` / `master:write`; creates take `Idempotency-Key`,
   edits and archive `If-Match`.

3. **The order.** `sales_orders.agent_id` and `sales_orders.commission_agreement_id` (nullable).
   `PUT /orders/sales-orders/{id}/agent {agent_id, commission_agreement_id?}` (`trade:write`,
   `If-Match`) on an open order (not closed or cancelled; status is checked before the version):
   - without an explicit agreement, the **one** agreement of that representative that is active,
     in its dates on the order's date and covers the order's buyer and destination applies;
     several are 409 `agreement_ambiguous` with `candidates` (id, name, dates — no terms); none
     sets the representative with `commission_agreement_id: null` and a `no_agreement` entry in
     the response's `warnings`;
   - an explicit agreement must exist (404 `agreement_not_found`), belong to the representative
     and cover the order (else 422 `agreement_not_applicable`);
   - `agent_id: null` removes both.
   The **order's date** is its proforma invoice date, else the day it was created (UTC); the
   **destination** is the buyer's country (the same rule the order's required documents use;
   an archived buyer keeps its country for matching). The
   routes live under `/orders/sales-orders/…` like every other sales-order route (the ticket's
   shorthand wrote `/sales-orders/…`). `SalesOrderRead` gains `agent_id`, `agent_name` and
   `commission_agreement_id`; the order never carries the agreement's terms.

4. **Archive.** `DELETE /commission-agreements/{id}` archives (204) unless a live, open (not closed
   or cancelled) sales order uses the agreement: 409 `agreement_in_use` listing the orders.
   This holds when the two run at the same time: archive locks the agreement `FOR UPDATE` and
   then looks for open orders; setting an order's representative locks the agreements it reads
   `FOR SHARE` until its transaction ends. Whichever comes second waits: an archive then sees the
   order (409), and an order then no longer finds the archived agreement (404 for an explicit
   pick, no agreement and a warning otherwise). Shared locks don't block each other, so orders
   pointing at one agreement don't queue.

5. **Terms are finance-sensitive** (ADR 0025/0145). Commission is a cost of the sale and, with the
   price, reveals the margin. Without changing the policy's contract, the terms follow it on the
   sales-order resource: a caller sees `rate_pct` and `amount` only when
   `field_visible(policy, cost, sales_order)` **and** `field_visible(policy, margin,
   sales_order)`. Otherwise they read as null, and the read says so with the same flags as every
   other record with hidden fields (`costs_visible: false`, `hidden_fields` listing the hidden
   classes among `cost` and `margin`) — fixed viewers (no `trade:write`, no
   `finance:read`) and custom roles that hide costs or margins on sales orders (e.g. "Sales
   without costs") — and creating, changing or archiving an agreement is 403 `costs_hidden`
   ("nobody enters what they can't see", ADR 0145 §7). Everyone with `master:read` still sees the
   representative, the agreement's name, scope, basis, dates and status, and an order's
   representative and agreement id.
   The record history has no hiding rule for agreements (`HISTORY_RESOURCES` is part of the
   policy module), so audit entries record **that** a term changed (`{"changed": true}`) and never
   its values; events carry the name, representative and status only. The agreement's current
   terms are its read.

6. **Subjects.** `commission_agreement` is a record subject (comments, files, tasks,
   interactions), read with `master:read`, written with `master:write`; the subject CHECKs are
   read from the catalog and extended (migration 0461 pattern).

7. **Not here.** Calculating the commission (FOB value = invoice value less the freight and
   insurance the incoterm includes, from the costing helpers), accruals, payables, statements and
   the frontend belong to the following tickets. Agreements don't appear in exports or reports
   yet; when they do, their terms must be marked cost-and-margin columns on the sales order.

## Consequences

- The payable ticket reads `sales_orders.commission_agreement_id` and the agreement's basis and
  terms; an order's agreement can only be archived once the order is closed or re-pointed.
- A role that hides only margins on sales orders also hides commission terms: deliberate, since
  the commission rate with the price reveals the margin.
- History shows term changes masked for everyone, finance included; finance reads the current
  terms from the agreement.
