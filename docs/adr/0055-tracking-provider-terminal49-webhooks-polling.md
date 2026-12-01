# 0055 · Container tracking: Terminal49 first, DCSA model inside, webhooks first, polling fallback

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.9, §16 M9, ADR 0004 (`TrackingProvider` "chosen in M9"), 0009 §6, 0035

## Context

M9 needs one real container-tracking aggregator plus direct DCSA Track & Trace where carriers
publish it. Options checked on 2026-12-01:

| Provider | Public API docs | Webhooks | Signature | Pricing / terms seen |
|---|---|---|---|---|
| Terminal49 | Full, public (terminal49.com/docs): tracking requests by BL / booking / container, shipments, containers, transport events, vessels | Yes; event catalog of ~40 events incl. transshipment, estimated ETA, last-free-day changes | `X-T49-Webhook-Signature` = hex HMAC-SHA256 of the raw body | Free plan 10 active containers with create-only API; read API and webhooks on Pay-as-you-go / Enterprise, per container (price on request) |
| Vizion | Public docs (references + updates) | Yes | HMAC + IP allow-list (header not confirmed) | Plans from ~$119/month listed, otherwise on request |
| ShipsGo | v2 reference, mostly behind sign-up | Yes | Not documented publicly | Credit based |
| Portcast | OpenAPI mirror only | Push via `callback_url` | Not documented publicly | On request |

## Decision

1. **Terminal49 is the first real adapter** (`app/clients/tracking/terminal49.py`): the most
   complete public documentation (endpoints, payload examples, event catalog), a verifiable
   webhook signature, idempotency guidance (`data.id`), last-free-day data for demurrage, and a
   free tier to develop against. Implemented against the documented API: `POST /v2/tracking_requests`
   (`request_type`, `request_number`, `scac` or `auto_detect_vocc_scac`, `ref_numbers` carrying our
   subscription id), `GET /v2/tracking_requests/{id}?include=tracked_object`,
   `GET /v2/shipments/{id}?include=containers`, `GET /v2/containers/{id}/transport_events`
   (following `links.next`), `PATCH /v2/shipments/{id}/stop_tracking`. 422 → rejected for good;
   429 / 5xx / network → retried. Using the paid read API needs the tenant-facing plan decided by
   the business (TODO: paid service, ask before enabling in a cell).
2. **DCSA inside.** Every adapter maps to DCSA Track & Trace: event type
   (transport / equipment / shipment), code (DEPA, ARRI, LOAD, DISC, GTIN, GTOT, STUF, DROP ...),
   classifier (PLN / EST / ACT), UN/LOCODE, vessel name/IMO, voyage, container, empty indicator,
   plus the provider's raw payload for that event. Terminal49 event names map one-to-one
   (`EVENT_MAP`, tested for every name); berthing is folded into arrival; availability / LFD
   changes carry no event and trigger a fetch. Estimates keep their provider id across revisions,
   so an estimate is stored per (id, time).
3. **DCSA Track & Trace skeleton** (`dcsa.py`) for carriers hosting the standard: event mapping
   is implemented and tested; polling `GET /events?carrierBookingReference=|transportDocumentReference=|equipmentReference=`,
   event subscriptions and the `Notification-Signature: sha256=` header are `TODO(verify)` per
   carrier, so it subscribes "polling only". No scraping and no CAPTCHA bypass anywhere.
4. **Subscriptions** (`tracking_subscriptions`) record shipment, container/booking/BL number,
   provider, external ids and status. Subscribing in the API only records the wish
   (`pending`); all provider calls happen in the worker (CLAUDE.md rule 4): register, poll, stop.
5. **Webhooks first.** `POST /api/v1/webhooks/tracking/{provider}`: the adapter verifies the
   signature (401 otherwise; a missing secret fails closed), the delivery is claimed in the global
   `webhook_events` log (sources `terminal49`, `dcsa`, `fake_tracking`; CHECK widened in 0025) and a
   replay answers `200 duplicate`. Terminal49 signs the body only (no timestamp), so freshness can't
   be checked; replays are harmless because events are also unique per
   `(tenant, shipment, provider, provider_event_id)`. Tenants are found with
   `tenants_for_tracking_key(provider, key)`, SECURITY DEFINER owned by the scheduler role,
   returning tenant ids only. One provider shipment tracked by two tenants reaches both.
6. **Polling fallback.** Beat runs `eximflow.tracking.poll_scan` every 5 min; it fans out one
   `poll_tenant` task per tenant from `due_tracking_poll_tenants` (tenant ids only). The worker
   claims due subscriptions with `FOR UPDATE SKIP LOCKED` and a 15-min lease, calls the provider
   outside any transaction, then applies the result in a new one. Every webhook pushes the next
   poll out by `TRACKING_POLL_INTERVAL_S` (6 h), so polling runs only when webhooks go quiet; a
   hint delivery (minimal payload) asks for a poll now. Failures back off 5 min doubling, capped
   at the interval; a rejection marks the subscription `failed`.

## Consequences

- Swapping or adding a provider is an adapter plus a `WEBHOOK_SOURCES` entry; nothing above the
  port knows vendor vocabulary.
- `TODO(verify)`: Terminal49's answer to a duplicate tracking request (a crash between its 201 and
  our commit re-sends the request), whether `estimated_event` ids change per revision, the accepted
  `include` names on transport events, the `application/vnd.api+json` content type, the cancel
  endpoint for requests never linked to a shipment; all DCSA items in point 3.
- `webhook_events` grows with tracking traffic; the M12 purge job covers it.
