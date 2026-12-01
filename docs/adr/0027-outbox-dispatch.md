# 0027 · Outbox dispatch: leases, idempotent sends, undo, quiet hours, rate limits

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §3.3, §8.7, §16 M5 ("killing a worker mid-send never sends twice")

## Decision

1. **Fan-out.** Beat runs `eximflow.outbox.scan` every 5 s; it gets tenant ids from the
   `due_outbox_tenants` SECURITY DEFINER function (ADR 0009) and enqueues one
   `eximflow.outbox.dispatch_tenant` per tenant on the `integrations` queue.
2. **Three steps, no transaction across the network.** (a) In one tenant transaction claim due items
   with `FOR UPDATE SKIP LOCKED`, re-verify recipients against master data, re-run the content scanner,
   apply quiet hours and rate limits, then mark the item `dispatching` with `attempts += 1` and a lease
   (`next_attempt_at = now + 5 min`). (b) Send through `MessagingSender` with the item's idempotency key.
   (c) In a new transaction record `sent` + provider message id, or retry, or fail — only if the item is
   still `dispatching` with the same attempt number (a slower, stale worker can't overwrite).
3. **Crash safety.** Migration 0012 replaces `due_outbox_tenants` so `dispatching` items whose lease
   expired count as due, and they are re-claimed. A crash before the send just re-sends later; a crash
   after the provider accepted it re-sends with the same idempotency key, and the adapter MUST return
   the first receipt (the fake does; real adapters arrive with integrations — TODO(verify) the channel
   APIs' idempotency, else keep a durable sent-key record).
4. **Retries**: exponential backoff with equal jitter (base 30 s, cap 1 h), max 8 attempts, then
   `failed` + `outbox.failed` event + audit. Non-retryable adapter errors fail at once; unexpected
   adapter exceptions are retried.
5. **Undo**: automatic actions get `not_before = now + 30 s`; `POST /outbox/{id}/undo` cancels only a
   `pending` item strictly inside its window (409 after). Human-approved items have no undo window.
6. **Quiet hours** (default 20:00–08:00) in the recipient's zone (party country → representative zone,
   else the tenant's zone) hold *automatic* messages until the window ends without spending an attempt.
   A person approving a message chose "now", so approved messages ignore quiet hours.
7. **Per-recipient rate limit** (default 10 per hour per party, all channels) through a `RateLimiter`
   port (Redis fixed window; in-memory fake). Over the limit or limiter unavailable → held, never sent
   unchecked.

## Consequences

- Delivery is at-least-once to the adapter and exactly-once in effect given the adapter contract.
- A `dispatching` item is invisible to undo; the window is over by then anyway.
