# 0035 · Integrations: Composio port, signed webhooks, inbox storage

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0004, 0006, 0009; BUILD_PROMPT §3.3, §4, §8.1, §12, §13
- Amended by: ADR 0108 (pinned toolkit versions on every execute; inbound files are file
  objects downloaded through the port; WhatsApp media and Outlook attachment fetches)

## Context

Email (Gmail, Outlook) and WhatsApp Business reach us through Composio. Events arrive as signed
webhooks that don't name our tenant; providers redeliver; message volume is large; message text is
untrusted and may hold bank details.

## Decision

1. **Composio port** (`app/clients/composio/`, composio==0.34.0, verified against the SDK source and
   docs.composio.dev on 2026-12-01): `create_connect_link` (SDK `connected_accounts.link`; `initiate`
   is deprecated for Composio-managed OAuth), `get_account`, `delete_account`, `create_trigger`,
   `execute`. The SDK is synchronous and runs in a worker thread. Composio's `user_id` is our tenant
   id. We store only the connected-account id, never OAuth tokens. Triggers:
   `GMAIL_NEW_GMAIL_MESSAGE`, `OUTLOOK_MESSAGE_TRIGGER` (sends only the message id; the ingest task
   fetches the message with `OUTLOOK_GET_MESSAGE`). Composio documents no inbound-message trigger
   for WhatsApp (only `WHATSAPP_MESSAGE_STATUS_UPDATED_TRIGGER`): the normaliser accepts the WhatsApp
   Cloud API message shape and the trigger is `TODO(verify)`.
2. **Signature verification** is our own pure code (`app/core/webhook_signing.py`), the Standard
   Webhooks scheme both providers use: HMAC-SHA256 over `id.timestamp.body`, base64, `v1,` entries,
   5-minute tolerance both ways. Composio keys with the secret's UTF-8 bytes (as the SDK does);
   Clerk/Svix with the base64 part after `whsec_`. A missing secret fails closed (401).
3. **Replay log `webhook_events` is global** (no `tenant_id`): replays must be caught before the
   tenant is known, and Clerk events create tenants. It holds source, event id (unique per source),
   type, body SHA-256, status, attempts and times; never payloads. The claim takes a row lock that
   is held while the tenant work runs, so concurrent duplicates serialise; handled events
   (`enqueued`, `processed`, `ignored`) answer `200 duplicate`.
4. **Tenant resolution** uses `tenant_for_composio_account(text)`, a SECURITY DEFINER function owned
   by `eximflow_scheduler` that returns a tenant id only (the ADR 0009 §6 pattern). Unknown or
   disconnected accounts are acknowledged as `ignored` so Composio stops retrying.
5. **The queue carries a storage key, not content.** The verified event body is written to the
   tenant's object storage and the `ingest` task receives its key; message text never sits in Redis.
6. **`messages` is range-partitioned by month** (ADR 0006), PK `(id, created_at)`, a DEFAULT
   partition and `ensure_message_partitions(from, months)` (SECURITY DEFINER, capped at 24 months,
   executable by the app role). Postgres can't enforce a unique key across partitions without the
   partition key, so idempotent inbound is enforced by **`message_keys`** (unique
   `(tenant_id, provider, provider_message_id)`), claimed first in the ingest transaction; a replay
   changes nothing. `message_attachments.message_id` has no foreign key (ADR 0015 §3).
7. **Bodies live in object storage**, not in rows: `messages/<provider>/<hash>/body.txt|.html` (key
   derived from the provider message id, so a retried task overwrites the same object) and
   attachments content-addressed at `attachments/<sha256>`. Rows keep a 280-character preview and
   a whitelisted header subset (threading and authenticity headers only). The API returns plain
   text, never HTML.
8. **Side effects.** Sending goes only through the outbox: `ComposioMessagingSender`
   (`app/clients/channels/`) handles outbox kinds `email.send`, `whatsapp.send` and
   `integration.disconnect` for the dispatcher being built in `app/clients/messaging/` (wiring note
   in `app/clients/channels/base.py`). Disconnect marks the connection `disconnected` at once (its
   webhooks are ignored from then on) and revokes the Composio account through the outbox, so a
   failed revocation is retried. Connect and sync call Composio synchronously because the person is
   waiting for the sign-in link; they send nothing to anyone.
9. **Threads** are keyed by the provider's thread id (Gmail `threadId`, Outlook `conversationId`,
   WhatsApp sender number). A WhatsApp message a member forwards to the business number (the
   forwarding path) starts its own thread, because it belongs to someone else's conversation.
   Order/shipment links are plain UUIDs until those modules merge; candidate references
   (container, BL, booking, invoice, PO, our numbering series) are stored on the thread for the
   intake workflow.

## Consequences

- Retention: `webhook_events` grows forever; the app role has no DELETE on it. A maintenance job
  (M12) should purge rows older than the providers' retry window.
- Monthly `messages` partitions must be scheduled like the AI log partitions (open item).
- Unverified details are marked `TODO(verify)`: WhatsApp inbound trigger and media download
  arguments, `OUTLOOK_SEND_EMAIL` argument names, `GMAIL_GET_ATTACHMENT` result shape, the
  connection-expiry event type, `attachment_list` item field names.
