# 0040 · Cross-module foreign keys; outbound delivery through Composio with durable sent keys

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0006, 0009 §8, 0021 §7, 0026, 0027 §3, 0030 §2, 0034 §4, 0035 §8–9
- Amended by: ADR 0108 (§8: attachments are staged and sent, Outlook sends every
  recipient; failures before the send are never `delivery_unconfirmed`)

## Context

Modules built in parallel linked to each other with plain UUIDs ("foreign keys are added when
the tables merge"). The outbox dispatcher (ADR 0027) sends through a `MessagingSender` whose
contract is "a repeated send with the same idempotency key returns the first receipt"; Composio's
send tools take no idempotency key.

## Decision

### Foreign keys (migration 0020, hand-written)

1. Every link between modules is now a foreign key. `ON DELETE` keeps history: **RESTRICT** for
   business records (documents → shipment / sales order / purchase order, shipments → sales order /
   LC, LCs → shipment / sales order, check runs and discrepancies → shipment, required documents →
   shipment, typed approval subjects), **SET NULL** for links that a record outlives (conversation
   → party / shipment / order / connection, attachment → document, discrepancy → subject document,
   requirement and document → source message, cargo line → sales order line, feedback → field
   correction). Nothing cascades.
2. `messages` is partitioned (no unique `id`), so references to a message point at its key row:
   `message_keys.message_id` is now unique and is the FK target.
3. `message_threads.order_id` is the **sales order** (the customer's order). Purchase-order
   conversations need their own column later.
4. Approvals keep `(subject_type, subject_id)`; Postgres-generated columns
   (`subject_shipment_id`, `subject_document_id`, `subject_discrepancy_id`, `subject_quotation_id`,
   `subject_sales_order_id`, `subject_purchase_order_id`) carry RESTRICT FKs, so a typed subject
   must exist and can't be deleted under a pending or decided approval. Other subject types stay
   free-form.
5. Existing rows: each FK is added `NOT VALID` and validated only when no row points at a missing
   record (checked with FORCE RLS switched off inside the migration transaction, because FK
   checks ignore RLS but owner queries don't). Orphans are kept (never deleted or nulled); the
   constraint still checks every new or changed reference.
6. Plain FKs (not `(tenant_id, id)` composites): services resolve links through RLS-scoped reads
   first (shipment create/update → sales order, LC, ports; inbox link → shipment / order; checks →
   documents), and a foreign-key violation that slips through is a **422** problem+json
   (`linked_record`), not a 409. Composite tenant FKs were considered; they need unique
   `(tenant_id, id)` on every target and `SET NULL (col)` lists, for little gain over RLS-checked
   lookups with UUIDv7 ids.
7. `shipment_doc_requirements.document_type_code` has **no** FK: rule packs name pack-specific
   types (ENS, ISF, …) beyond the global registry.

### Outbound delivery (`MESSAGING_PROVIDER=composio`)

8. `ComposioOutboundSender` (`app/clients/messaging/composio.py`) adapts `OutboundMessage` to the
   integrations module's channel adapter (`ComposioMessagingSender`): it picks the tenant's
   sending account (`SendingConnections`: active Gmail, then Outlook, for email; the WhatsApp
   number for WhatsApp; longest-connected first) and builds the `email.send` / `whatsapp.send`
   payload, which the adapter validates again. Attachments are refused (`attachments_unsupported`,
   TODO(verify) Composio's attachment arguments) rather than sent without the file; WhatsApp takes
   one recipient per message.
9. **Durable sent keys** (`outbound_sends`, unique per tenant + idempotency key), each step its own
   committed transaction: claim (`sending`) → provider call → record `sent` + provider id, or
   `failed` (refused before delivery: a retry may send), or `unconfirmed` (outcome unknown).
   A repeated claim returns the first receipt (`sent`), says "retry later" while another call is
   in flight (`sending` younger than the outbox lease), and **never re-sends** an `unconfirmed`
   or stale `sending` key: the item fails with `delivery_unconfirmed` and the Approvals/outbox
   screens tell a person to check the sent folder. Safer for the customer: a duplicate to a buyer
   or bank is worse than a visible "please check".
10. Error mapping: Composio 429 is "certainly not sent" (`ComposioUnavailableError(not_sent=True)`)
    → `failed` + retryable `provider_unavailable`; timeouts, dropped connections and 5xx may have
    delivered → `unconfirmed`; 4xx / unsuccessful tool results → `failed` + permanent
    `provider_rejected`; no active account → permanent `no_connection`; unexpected adapter
    exceptions after the claim → `unconfirmed`.
11. Non-message outbox kinds with a channel adapter (`integration.disconnect`) are carried out by
    the dispatcher through `actions` (same lease/attempt/backoff rules), instead of failing
    `no_handler`.

## Consequences

- Killing a worker between the provider call and "marked sent" never sends twice (integration
  test with a fake Composio that crashes after accepting); a crash after the receipt is stored
  replays the receipt.
- An unconfirmed message needs a person; TODO(verify): reconcile against the provider (Gmail sent
  folder search by a custom header) to settle unconfirmed keys automatically.
