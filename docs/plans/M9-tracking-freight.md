# M9 · Tracking and freight

Scope: `TrackingProvider` port (Terminal49, DCSA Track & Trace skeleton, fake), DCSA-normalised
events, ETA updates, rolled / transshipment / ETA-slip detection, free-time alerts, buyer-update
drafts, ExceptionPlanner, FreightGraph (requests, reply reading, landed cost, recommendation,
booking request). ADRs 0055-0057.

## Tables (migration 0025, down 0015)

`tracking_subscriptions`, `tracking_events`, `vessel_positions`, `shipment_exceptions`,
`freight_quotes`, `freight_quote_lines` (all tenant RLS). `shipments.baseline_eta`,
`shipments.tracking_delay_hours`; task source `tracking`; webhook sources `terminal49`, `dcsa`,
`fake_tracking`; functions `tenants_for_tracking_key`, `due_tracking_poll_tenants`.

## Endpoints

- `GET /shipments/{id}/tracking`, `GET|POST /shipments/{id}/tracking/subscriptions`,
  `DELETE /shipments/{id}/tracking/subscriptions/{sub}`; map includes `vessel_position` and
  `latest_event`.
- `GET /shipments/{id}/exceptions`, `GET /shipments/{id}/exceptions/{exc}`,
  `POST /shipments/{id}/exceptions/plan`, `POST /shipments/{id}/exceptions/{exc}/choose`.
- `GET|POST /freight-quotes`, `GET|PUT /freight-quotes/{id}`, `POST /freight-quotes/{id}/confirm`,
  `POST /freight-quotes/requests`, `POST /freight-quotes/{id}/parse-reply`,
  `POST /freight-quotes/compare`, `POST /freight-quotes/{id}/booking-request`.
- `POST /webhooks/tracking/{provider}`.

## Acceptance (§16 M9)

- Simulated event streams produce correct stage transitions and alerts:
  `tests/integration/tracking/test_m9_acceptance.py` (full voyage: gate-in → load → departure →
  at_sea through the guard → ETA slip → transshipment → arrival → arrived → free-time timers at
  T-48/24/0 h with a frozen clock; replay idempotency; clearance missing; stage behind; rolled
  container → exception plan; transshipment dwell).
- Quotes normalise to landed cost correctly: `tests/services/freight/test_landed_cost.py`,
  `tests/integration/tracking/test_freight_api.py`.

## Demo

1. `POST /shipments/{id}/tracking/subscriptions {"ref_type":"container","ref_value":"CSQU3054383"}`.
2. Worker registers it; Terminal49 webhooks (or polls) bring events; watch the shipment move to
   At sea / Arrived and the buyer-update drafts appear in Approvals.
3. `POST /freight-quotes/compare` on the lane; `POST /shipments/{id}/exceptions/plan
   {"kind":"rolled_container"}` and choose an option.

## Risks

Terminal49's read API and webhooks are paid (per container): enabling it in a cell is a business
decision. Unverified provider details are listed in ADR 0055.
