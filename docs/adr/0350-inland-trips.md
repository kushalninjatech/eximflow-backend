# 0350 · Inland trips: child records of the shipment, written by the coordinator

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0002 (single writer), 0003 (packs own jurisdiction data), 0074 (archive, not delete),
  0071 (status tracks); hard rules 8 and 9
- Screens: SHP-18, SHP-03a · Build Map: BM-91

## Context

A shipment has inland legs: the truck or rail trip from the factory to the port (pre-carriage) and,
for imports or DAP/DDP sales, from the port to the buyer (on-carriage). Exporters chase them daily
by phone: who carries, which vehicle and driver, which consignment note and transport permit, which
containers, when it left and arrived.

## Decision

1. **Child records, not status.** `inland_trips` (one row per trip) and `inland_trip_containers`
   (the containers on it) belong to one shipment. Trips don't move the status tracks. They are
   written only through `ShipmentCoordinator.apply` with two proposals, `TripRecorded` and
   `TripUpdated`, so the shipment's `version`, audit entry and events stay consistent
   (`shipment.trip_recorded`, `shipment.trip_updated`, payload `trip_id` and `status`). A closed
   shipment refuses trip writes, like every other proposal.
2. **Two versions.** `If-Match` and `ETag` carry the trip's own `version`; each real change also
   bumps the shipment's version by one. A PATCH that changes nothing bumps neither.
3. **Status flow** `planned -> dispatched -> in_transit -> delivered`; any trip that is not
   final can be `cancelled` (the reason goes in `notes`); trips are never deleted. A trip may
   skip ahead (recorded after the fact) but never go back, and `delivered` and `cancelled` are
   final: 409 `trip_transition_invalid`. This check answers before the `If-Match` check. Moving to
   `dispatched`, `in_transit` or `delivered` sets `departed_at` to now when it is empty;
   `delivered` sets `arrived_at` the same way. Times sent by the client win.
4. **Transporter.** A live party with the role `trucker` or `freight_forwarder`, or just a name.
   One of the two is required (422 `trip_transporter_missing`); a party that is archived, missing
   or has neither role is 422 `trip_transporter_invalid`. With a party, `transporter_name` is the
   party's display name (legal name when none).
5. **Containers** on a trip must be live containers of the same shipment (422
   `trip_container_foreign`). Sending `container_ids` in a PATCH replaces the set.
6. **Transport permit** is free text plus an optional validity (`transport_permit_no`,
   `transport_permit_valid_until`). Which permit a country uses (an e-way bill in India, a CMR
   note in the EU) is pack data owned by the country-pack epic; nothing here is jurisdiction
   specific (hard rule 9).
7. **Create** always makes a `planned` trip: the create body has no status or actual times.

## Consequences

- The frontend gets `GET/POST /shipments/{id}/trips` and `PATCH /shipments/{id}/trips/{trip_id}`
  (operation ids `list_trips`, `create_trip`, `update_trip`).
- Both tables are tenant tables with forced RLS; the migration is `0430`.
- No costs, tracking of vehicles or pack data for permits (other epics).
