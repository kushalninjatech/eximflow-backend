# 0145 · Custom roles and one field-visibility policy

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0025 (who sees costs and margins), 0031 (sensitive document fields), 0077 (fixed
  roles), 0079 (bank details); BUILD_PLAN P1-W1 `platform-access`, Build Map row 4
- Related: 0146 (API keys act through the same policy), 0147 (webhook payloads), 0210 (MCP grants)

## Context

Seven fixed roles (ADR 0077) decide what a member may do; a single boolean, `can_see_costs`,
decided what they may see, and it was computed in a dozen places (`costs_visible=` in
`api/deps.py`, `hide_cost=` in the file and document services, the outbox dispatcher's re-check at
send time, Purser, the record framework's `SubjectAccess`). Customers need roles such as "Sales
without costs": people who write quotations but never see what we pay, our margin or who the
supplier is (back-to-back trading). With a boolean in many places, one missed site leaks.

## Decision

1. **One policy object, one function.** `app/core/access_policy.py`: an `AccessPolicy` is the
   caller's permissions plus an explicit set of hidden fields; `field_visible(policy, class,
   resource)` is the only function that answers "may this caller see this class of fields here".
   Classes: `cost`, `margin`, `supplier`, `bank`. Resources: quotation, sales order, purchase
   order, cost sheet, freight (quotes, landed cost, exception plans), customs job, document,
   approval, bank account, supplier bill, outgoing payment, stock (lots and goods receipts),
   sample, product supplier (`RESOURCE_CLASSES` lists which classes each can carry).
   `can_see_costs` / `can_reveal_bank_details` remain only as the policy's base predicates; an AST
   test fails on any other caller, and another fails on `permissions_for(member.role)` /
   `ROLE_PERMISSIONS[...]` outside the role catalogue (members may hold custom roles).
2. **Fixed roles unchanged.** `base_hidden(permissions)`: cost, margin and supplier are hidden
   without `finance:read` or `trade:write` (ADR 0025); full bank numbers on bank accounts without
   `bank:reveal` (ADR 0079); bank fields read from documents without `finance:read` (ADR 0031, as
   before). Property tests check every fixed role against the old predicates.
3. **Custom roles hide more, never reveal more.** `custom_roles` (name, description, permissions,
   hidden fields). A role's policy is `base_hidden(its permissions) ∪ its rules`; a rule names a
   class and a resource, or a class everywhere. Owner-only powers (`workspace:data`) are never
   assignable; `tenant:read` is always granted. Stored values the code no longer knows fail closed:
   an unknown permission is dropped, a rule naming an unknown resource hides its class everywhere.
   No CHECK constraint lists permissions or event types: both catalogues grow with every module.
4. **Assignment.** `memberships.custom_role_id` (set with `PATCH /workspace/members/{id}
   {custom_role_id}`; null clears it). The custom role replaces the fixed role's permissions; the
   fixed `role` stays as the member's role class (the approval-limit fallback of ADR 0077 §5 and
   labels). A member whose custom role can't be read gets `LOCKED_POLICY` (the workspace, nothing
   sensitive). `AuthService.resolve`, `MemberDirectory` (notifications, the dispatcher's send-time
   re-check, inbox assignment) and API keys all resolve members the same way.
5. **No escalation, no lockout.** Nobody creates, edits, assigns or delegates (API key, webhook
   subscription) access that isn't `is_within` their own — no extra permission, no field they
   can't see. Owners never get a custom role (making someone an owner clears it), so a workspace
   always keeps full access. Nobody removes `members:manage` from themselves through a role. A
   role in use (members, webhook subscriptions) can't be archived (409).
6. **Enforcement points routed through the policy:**
   - order reads redact each class separately per resource (`OrderBase._sees`): quotation and
     sales-order headers and lines, versions, margin approvals (and the below-floor 409 no longer
     quotes the margin to someone who can't see it), purchase-order amounts and supplier
     (`supplier_id` is now nullable on reads), the PO board's totals, and grouping POs by supplier
     (403 when suppliers are hidden);
   - cost sheets and the costing calculator need cost and margin; freight quotes, landed cost and
     exception plans need cost on freight (`require_field`, `require_cost_access`);
   - broker charges on customs jobs (previously shown to every reader: a leak under ADR 0025, now
     closed for fixed roles too) and amounts of approvals that are costs (`select_freight_quote`,
     `move_money`);
   - supplier-cost documents (`cost_documents_visible`: cost and supplier on documents) in lists,
     files, search, lookup, extraction runs (previously unchecked), Purser's document search
     (previously unchecked; bank fields there are masked by the same policy), message
     attachments at compose, approval and send time, inbox attachments' links, and
     notifications about such documents;
   - record history: audit `changes` of hidden fields become `{"changed": true}` (shown masked),
     in a record's history and the workspace log alike (`redact_changes`);
   - exports: sensitive columns carry their class and resource; quotations and sales orders now
     offer `cost_total`, `margin_amount`, `margin_pct` as optional columns to callers who see them
     (ADR 0025 said "never exportable"; the policy now decides), and asking for a hidden one is
     403 `costs_hidden`.
6a. **Amendment (integration with build 3, 2026-12-02).** The modules merged alongside route
   through the same function: import purchase orders' expected duty (a PO amount); supplier bills
   and payments to suppliers (`payables_visible`: cost and supplier on the resource, else 403
   `costs_hidden`); lots' purchase price and supplier, and goods receipts' supplier (stock);
   sample costs; the shipment consistency view (supplier-cost documents); importing open orders
   (sales-order writes). Sales-side money (order money, the owner dashboard, buyer statements)
   carries prices to customers and receivables gated by `finance:read`, no cost, margin or
   supplier field. An AST test checks every visibility flag `api/deps.py` hands a service.
6b. **Amendment (reports, product quality, shadow mode).** Report columns, filters and groups
   marked `costs` (ADR 0110) now name their class: the order book's `unit_cost` and
   `balance_cost` are cost, `margin_pct` margin, `supplier` (and its filter and grouping)
   supplier, decided on the sales order (`report_visibility`). The report engine selects only the
   columns the caller sees, so the SQL never reads a hidden one; export jobs walk the report with
   the requester's current policy, custom role included, and the download is refused while the
   job lists a column they may no longer see. A product's approved suppliers are supplier master
   data (ADR 0134): permissions alone don't hide them (viewers keep seeing them, without the last
   price, which follows cost), but a custom role hiding suppliers (everywhere or on
   `product_supplier`) gets 403 `costs_hidden` on the whole list (`SUPPLIER_MASTER_DATA`). Shadow-mode samples taken from
   supplier-cost documents are emptied for readers who can't open those documents. Product
   certificates, inspections and certificates of analysis name no supplier and carry no cost.
7. **Writes.** Nobody enters what they can't see: unit costs or suppliers on lines, broker
   charges, any purchase order (all costs and a supplier) are 403 `costs_hidden` for a policy that
   hides them. Replacing quotation or sales-order lines that hold hidden costs is 409
   `hidden_fields_would_be_lost`; header edits work. Sales-order amendments keep hidden costs and
   suppliers on the lines they keep; a customs job saved without visible charges keeps them.

## Consequences

- Hiding margin alone is cosmetic where cost and price are both visible (margin is their
  difference); the role editor shows the classes, and roles that want real protection hide cost
  too ("Sales without costs" hides all three).
- New sensitive fields must be added to `SENSITIVE_FIELDS` and to the typed read builders; the
  AST tests catch new direct uses of the base predicates.
- Audit summaries (free text) are not redacted; they name records, not costs (one, "created
  purchase order … for <supplier>" on a sales order, still names the supplier: a follow-up).
- MCP grants (ADR 0210) reuse this policy: a grant's tools act with the member's policy narrowed
  to its scopes, exactly like an API key (ADR 0146).
