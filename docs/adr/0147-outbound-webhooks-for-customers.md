# 0147 · Outbound webhooks for customers

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0027 (outbox dispatch), 0035 (inbound webhooks, Standard Webhooks), 0067 (field
  encryption), 0076 (event hooks, notifications), 0145 (field policy)
- Implements: Build Map row 23 (webhooks), CLAUDE.md hard rule 4

## Context

Integrations want to hear about changes instead of polling. A webhook is a side effect that
crosses the network to a URL a customer chose: it must go through the outbox (hard rule 4), be
signed, survive receiver outages, never leak what the receiver's role can't see, and must not let
a customer point our servers at our own network.

## Decision

1. **Subscriptions** (`webhook_subscriptions`): URL, event types, a role the payloads are seen
   through (a fixed role other than owner, default viewer, or a custom role), a signing secret
   (`whsec_` + 32 random bytes, Standard Webhooks format, shown once, encrypted at rest with the
   field-encryption envelope, never exported or audited), status. Creating or changing one needs
   `integrations:manage`; its role must be within the creator's access (ADR 0145) and able to read
   every event it names. Setting one up is the person's standing decision to send those events to
   their own endpoint, so deliveries need no per-event approval (hard rule 2 is about third
   parties).
2. **Event catalogue** (`app/core/webhook_events.py`): `shipment.created`,
   `shipment.track_changed` (any track, and the shipment's own status), `document.finalized`
   (finalised or issued), `invoice.finalized`, `payment.received`, `approval.decided`,
   `party.created`, `party.updated`, `quotation.created`, `sales_order.created`,
   `goods_receipt.posted`, plus `webhook.test`. Not yet exposed (follow-ups, each needs its own
   payload rules): supplier bills and payments out (costs and a supplier), lot allocations,
   advances applied or released, samples. Each names the domain events that feed it and the permission its role needs.
3. **Thin, allow-listed payloads**: `{id, type, created_at, workspace_id, schema_version,
   data: {object: {type, id, url}, …allow-listed fields}}`. Fields are copied from the domain event
   by allow-list (domain events never carry costs, ADR 0025), then passed through `redact` for the
   event's resource; events about supplier-cost documents reach only roles that may open them.
   Receivers fetch the full record with an API key, through the same policy (ADR 0146).
4. **Fan-out in the transaction of the change**: an event hook (ADR 0076) writes one
   `webhook_deliveries` row and one outbox item (`webhook.deliver`, idempotency key per delivery)
   per active, matching subscription whose role may read the event. A rollback drops them. The
   hook appends no events, so it is registered to see events written by other hooks too
   (`event_hooks.register(..., nested=True)`; a customs-driven track change is delivered).
5. **Delivery through the outbox** (`WebhookDeliverySender`, an outbox action sender): read the
   delivery and subscription (archived or disabled: fail for good, no request), POST the stored
   payload's exact bytes, record the attempt. No transaction is held across the request. The
   dispatcher owns retries: exponential backoff with equal jitter (base 30 s, cap 1 h, 8
   attempts, ADR 0027). A 2xx is success; any other status, a redirect (never followed), a timeout
   or a connection error is retried; an address on a private network is never retried.
6. **Signing — Standard Webhooks**, as we verify inbound (ADR 0035): headers `webhook-id` (the
   event id, the same on every retry and redelivery so receivers can dedupe), `webhook-timestamp`
   (this attempt's Unix seconds), `webhook-signature` = `v1,<base64 HMAC-SHA256(key, id.ts.body)>`
   with the key the base64 part after `whsec_`. During a secret rotation the previous secret also
   signs (a second `v1,` entry) for `overlap_hours`. **Verifying**: recompute the HMAC over the raw
   body with your secret, compare in constant time against any `v1,` entry, and refuse timestamps
   more than 5 minutes old (any Standard Webhooks library does this; `verify_delivery` in
   `app/core/webhook_delivery.py` is the reference).
7. **SSRF**: URLs must be `https`, without credentials, not obviously internal (`localhost`,
   `.internal`, private IP literals). At send time the host is resolved and every address must be
   public (no loopback, private, link-local/cloud metadata, CGNAT, multicast, reserved); the
   request goes to the checked address with the original host as `Host` and TLS server name
   (httpcore's `sni_hostname`), so a second DNS answer can't redirect it. Development and tests may
   allow private targets (`WEBHOOK_ALLOW_PRIVATE_TARGETS`, refused outside development/test).
8. **Health and automatic disabling**: each attempt updates the subscription's consecutive
   failures; after `WEBHOOK_DISABLE_AFTER_FAILURES` (20) in a row spanning at least
   `WEBHOOK_DISABLE_MIN_FAILING_S` (24 h), the subscription turns off (`disabled`, reason
   `failing`), its queued deliveries are cancelled, and `webhook_subscription.disabled` notifies
   everyone with `integrations:manage` (new notification kind `integration_failed`, email on by
   default). A success resets the count. Enabling resets it too; missed events are redelivered
   by hand.
9. **Delivery log and manual twin**: `GET /webhook-subscriptions/{id}/deliveries` (status derived
   from the outbox item: pending, retrying, succeeded, failed, cancelled), `GET
   /webhook-deliveries/{id}` (payload and every attempt: status, time, the first 500 characters of
   the answer), `POST …/redeliver` (a new delivery of the same event), `POST …/test`. Deliveries
   and attempts are purged after `WEBHOOK_DELIVERY_RETENTION_DAYS` (30) once finished.

## Consequences

- Delivery is at least once; receivers dedupe on `webhook-id`.
- Retries span about two hours (8 attempts); longer outages end in `failed` deliveries that a
  person redelivers once the endpoint is back.
- Adding an event is a catalogue entry (sources, permission, allow-listed fields) and a label; a
  test checks each domain event feeds one public event.
- `TODO(verify)`: DNS-rebinding protection relies on httpcore's `sni_hostname` request extension
  (checked in httpcore 1.0.9's source); production cells should also restrict egress at the
  network layer (ADR 0069).

## Amendment 1 (2026-12-04): buying-side events

`SCHEMA_VERSION` is now `2026-12-04`. Eight public events join the catalogue; each is fed by an
existing domain event and carries only allow-listed fields (never amounts, prices or margins):

| Public event | Domain event | Subject, path | Needs | Fields (besides `object`) |
|---|---|---|---|---|
| `vendor_bill.created` | `vendor_bill.created` | `vendor_bill`, `/vendor-bills/{id}` | `trade:read`, payables | `ref`, `purchase_order_id`, `kind`, `match_status` |
| `vendor_bill.matched` | `vendor_bill.matched` | `vendor_bill`, `/vendor-bills/{id}` | `trade:read`, payables | `ref`, `match_status`, `from`, `to` |
| `payment_out.created` | `outgoing_payment.drafted` | `outgoing_payment`, `/outgoing-payments/{id}` | `finance:read`, payables | `ref`, `status` |
| `lot.allocated` | `lot.allocated` | `lot`, `/lots/{id}` | `trade:read` | `ref`, `allocation_id`, `target`, `target_ref`, `quantity`, `unit` |
| `lot.allocation_released` | `lot.allocation_released` | `lot`, `/lots/{id}` | `trade:read` | `ref`, `allocation_id`, `target_ref`, `quantity`, `unit`, `reason` |
| `advance.applied` | `advance.applied` | `advance`, `/advances/{id}` | `finance:read` | `advance_id`, `invoices` |
| `advance.released` | `advance.released` | `advance`, `/advances/{id}` | `finance:read` | `advance_id` |
| `sample.dispatched` | `sample.dispatched` | `sample`, `/samples/{id}` | `trade:read` | `courier`, `tracking_number`, `dispatched_on`, `feedback_due_on` |

- Fields listed are the most a payload carries; a field absent from the domain event's payload is
  omitted (`vendor_bill.created` has `kind` only for service bills and a null PO for them).
- **Payables**: supplier bills and payments out show what we pay and to whom, so a subscription's
  role must see both cost and supplier on the resource (`payables_visible`, ADR 0145) to read
  them. `readable` enforces it, so such a subscription is refused at creation
  (`event_not_readable`) and skipped at fan-out if its role is narrowed later.
- **Advance subject**: advance domain events are logged on the receipt that holds the advance;
  the spec's `subject_from` takes the advance id from the payload so the link is `/advances/{id}`.
- `payment_out.created` fires on `outgoing_payment.drafted`, which every new payment emits once
  (`outgoing_payment.recorded` follows for immediately recorded ones and would double-fire).
