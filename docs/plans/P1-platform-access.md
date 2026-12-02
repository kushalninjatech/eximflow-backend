# P1-W1 · platform-access: custom roles and field-level hiding, public API, webhooks

Branch `feat/platform-access` (wave P1-W1). Migration `0075` (down `0057`). ADRs 0145–0147.
Scope: Build Map rows 4 (custom roles and field-level hiding) and 23 (public API and webhooks for
customers); API_PLAN §2 (SET-07, SET-18, SET-19); CORE_PRODUCT_CHECKLIST §4.1. Row 21 (data
residency) moved to the global waves.

## Shape

```
member ── membership.role (fixed) ──┐
        └─ custom_role_id ──────────┴─▶ AccessPolicy (permissions + hidden fields)
API key (efk_…) ── member ∩ scopes ─────▶ AccessPolicy.narrow(...)
webhook subscription ── role ───────────▶ AccessPolicy
                                             │
                     field_visible(policy, class, resource)   ← the one function
                                             │
 order reads · boards · versions · cost sheets · freight · broker charges · approvals ·
 supplier-cost documents · search/lookup · history · exports · Purser · attachments · webhooks
```

## Tables (migration 0075, forced RLS on every table)

| Table | Holds |
|---|---|
| `custom_roles` | name (unique per workspace among live roles), description, permissions, hidden fields, version, archived |
| `memberships.custom_role_id` | the custom role a member holds (FK, RESTRICT) |
| `api_keys` | public `key_id` (globally unique), SHA-256 of the token, member, scopes, status, expiry, rotation link, revoke, last use, IP allow-list, rate limit |
| `api_key_requests` | the audit of key use: method, operation, path, IP, request id, outcome |
| `webhook_subscriptions` | URL, events, role or custom role, encrypted secret (+ previous during rotation), status, health |
| `webhook_deliveries` | one event for one subscription: payload, outbox item, attempts, last answer |
| `webhook_delivery_attempts` | each attempt: status code, time, error, answer excerpt |

Also: `tenant_for_api_key(text)` (SECURITY DEFINER, tenant id only), `purge_api_key_requests`,
`purge_webhook_deliveries`; notification kind `integration_failed` (live CHECK extended).

## Endpoints → screens

| Method + path | Screen |
|---|---|
| `GET /roles` (fixed + custom) · `GET /permissions` · `POST /roles` · `GET/PATCH/DELETE /roles/{role_id}` · `PATCH /workspace/members/{member_id} {custom_role_id}` | SET-07, SET-06 |
| `GET /api-scopes` · `GET/POST /api-keys` · `GET/PATCH /api-keys/{api_key_id}` · `POST …/rotate` · `POST …/revoke` · `GET …/requests` | SET-18 |
| `GET /webhook-events` · `GET/POST /webhook-subscriptions` · `GET/PATCH/DELETE /webhook-subscriptions/{id}` · `POST …/rotate-secret` · `…/enable` · `…/disable` · `…/test` · `GET …/deliveries` · `GET /webhook-deliveries/{id}` · `POST …/redeliver` | SET-19 |
| the `x-public` operations (shipments, orders, parties, products, documents, invoices, payments, reference) with an API key | public API |

## Acceptance (AI off) — `tests/integration/e2e/test_platform_access_acceptance.py`

1. Custom role "Sales without costs" sees no cost, margin or supplier anywhere: quotations, sales
   and purchase orders, the PO board, cost sheets, supplier-cost documents, search and lookup,
   record history, export columns and the export file.
2. An API key with read-only shipments scope lists shipments and is refused writes.
3. A webhook subscriber receives a signed `shipment.track_changed`; a failing endpoint is retried
   with backoff, then turned off with a notification.

## Tests

- Hermetic: policy properties (Hypothesis: rules never reveal, narrowing keeps field visibility,
  intersection within both, fixed roles equal ADR 0025/0031/0079), AST guards (no visibility
  decision outside the policy), key format/hashing/IP lists, signing against an independent
  Standard Webhooks implementation, URL/SSRF checks, transport (redirects, pinning, private DNS
  answers), event catalogue, public spec export, order redaction per class, key checks order.
- Docker: custom roles (CRUD, If-Match, escalation, owners, lockout, archive, isolation), field
  hiding per class across read paths and writes, API keys (hash at rest, scopes, public subset,
  revoked/expired/rotated, IP, rate limit, isolation, member removal), webhooks (fan-out, signed
  delivery, backoff, disable + notification, redeliver, test, rotation, role filtering, isolation),
  migration composition (live CHECK), RLS on every new table (`test_rls_all_tables`).

## Not in this wave

- Invitations with a custom role (invite with a fixed role, then assign).
- MCP grants (AG4) reuse `AccessPolicy.narrow` / `key_policy`.
