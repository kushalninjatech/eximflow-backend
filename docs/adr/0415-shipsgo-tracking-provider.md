# 0415 · ShipsGo as a container tracking provider (polling first, signed webhooks when configured)

- Status: accepted
- Date: 2026-12-06
- Extends: ADR 0004 (`TrackingProvider`), ADR 0055 (Terminal49 first, DCSA model inside)
- Screens: SHP-03h (no UI change) · Ticket: #321 (epic E11, BM-179)

## Context

The owner's carrier-API price comparison picked ShipsGo (about USD 2 per shipment) over Terminal49.
The `TrackingProvider` interface does not change: ShipsGo is a third adapter, selected by
`TRACKING_PROVIDER=shipsgo` with `SHIPSGO_API_KEY`. Terminal49 and DCSA stay as alternatives. Read on
2026-12-06 from the official reference, https://api.shipsgo.com/docs/v2/ (OpenAPI:
`/docs/v2/specs/openapi.json`).

## Decision

1. **Calls.** Base `https://api.shipsgo.com/v2` (`SHIPSGO_BASE_URL`), header `X-Shipsgo-User-Token`.
   `subscribe` = `POST /ocean/shipments` with `container_number` or `booking_number`, optional
   `carrier` (SCAC) and our subscription id as `reference`; the answer's `shipment.id` is the
   subscription's `external_id` and `external_ref`. A 409 `ALREADY_EXISTS` returns the existing
   shipment, so a retry after a crash costs no second credit. `fetch` = `GET /ocean/shipments/{id}`;
   `unsubscribe` = `DELETE /ocean/shipments/{id}` (404 is fine). 402 (no credits), 401/403, 429 and
   5xx are retryable `TrackingError`s; 400/404/422 are `TrackingRejectedError`s.
2. **Mapping** (table `MOVEMENT_MAP`, `movements[].event` is a closed enum of eight values; `status`
   `EST`/`ACT` is the DCSA classifier; the location role comes from comparing the port with the
   route's ports of loading and discharge, anything else on the vessel leg is a transshipment):

   | ShipsGo | DCSA event | notes |
   |---|---|---|
   | EMSH | equipment GTOT, empty | empty container released to the shipper, origin |
   | GTIN | equipment GTIN, laden | full gate-in, origin |
   | LOAD | equipment LOAD, laden | |
   | DEPA | transport DEPA | |
   | ARRV | transport ARRI | |
   | DISC | equipment DISC, laden | |
   | GTOT | equipment GTOT, laden | full gate-out, destination |
   | EMRT | equipment GTIN, empty | empty return, destination |

   The route's `date_of_discharge_predicted` is a further estimated ARRI at the port of discharge.
   An event name outside the table is kept as a raw event (`SHIPMENT` type, code `UNKN`, original
   name in `source_event`, payload in `raw`), never dropped. Shipment `status`: NEW and INPROGRESS
   are `awaiting`, UNTRACKED is `failed`, the rest (and any new value) `active`.
3. **Event ids.** ShipsGo movements have none. The id is built from shipment, container, event,
   port, vessel, voyage and classifier, plus the time for an estimate: replays map to the same
   event, a corrected actual time does not duplicate it, a moved estimate is a new row (the
   schedule's history is kept, as for Terminal49).
4. **Webhooks are signed, so they are accepted.** `X-Shipsgo-Webhook-Signature` is the hex
   HMAC-SHA256 of the raw body under the webhook's Secret Key (`SHIPSGO_WEBHOOK_SECRET`). ShipsGo
   calls validation optional; here a delivery with no configured secret, no header or a wrong
   signature is refused (`WebhookRejectedError`, 401). The route `POST /webhooks/tracking/shipsgo`
   already takes any registered provider, so `app/api/webhooks/tracking.py` is unchanged.
   Only `OCEAN.SHIPMENTS.SHIPMENT_*` events are ingested; `…_DELETED` stops the subscription.
   There is no timestamp in the signed data: replays are stopped by `event.id` (the delivery id)
   in the webhook log. Polling remains the fallback (ShipsGo allows 100 requests a minute).
5. **Not offered by ShipsGo:** last free day and vessel positions. Both stay empty for this
   provider (free-day alerts need Terminal49 or a manual date).
6. **Database.** The provider name is a CHECK-constrained enum (ADR 0006): `shipsgo` is added to
   `TrackingProviderName` and migration 0415 widens the three CHECKs.
7. **Production.** `TRACKING_PROVIDER=shipsgo` without `SHIPSGO_API_KEY` is a startup `ConfigError`
   (`production_checks`).

## Not verified (register entry ENG-SHIPSGO)

- ShipsGo has no bill-of-lading field: a BL number is sent as `booking_number`.
- Whether a booking number is accepted without `carrier` (the field is nullable in the docs).
- Everything about a live account: credit use per create, the real delay before a shipment leaves
  `INPROGRESS`.

## Consequences

Activation is an owner step: an API token, a webhook with its Secret Key on the dashboard pointing
at `/api/v1/webhooks/tracking/shipsgo`, and confirmation of the per-shipment price. No default
changes: `TRACKING_PROVIDER` still defaults to `terminal49`.
