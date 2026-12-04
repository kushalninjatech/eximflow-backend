# 0356 · Container load plan v1: computed sums and warnings, typical capacities, CLP type

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0092 (packing list), 0124 (compose document types)
- Screens: SHP-03e · Build Map: BM-93

## Context

Before stuffing, operations need to know whether each container's cargo fits its payload and
volume, which packages are not assigned to a container, and what to tell the warehouse. The packing
list already assigns packages to containers with weights and dimensions, but nothing sums them
against what the container can take, and there is no load plan document.

## Decision

1. **Computed on read, never stored.** `GET /shipments/{id}/load-plan` builds the plan from the
   latest packing list's package rows (per container), the container size-types and the DG data of
   the cargo lines. A shipment without a packing list gets its containers with zero loads. No 3D
   packing, stacking, axle loads or segregation tables in v1.
2. **Units** go through `packing.row_totals`: per-package weights to KGM and dimensions to MTR or
   volumes to MTQ with the Rec 20 conversions, never assumed. Gross weight is shown to 0.01 kg,
   volume to 0.001 m³ (CBM); utilisation to 0.1 %.
3. **Capacities** are two nullable columns on the global `container_types` table,
   `max_payload_kg` and `internal_volume_cbm` (migration 0436), seeded for the size-types a carrier
   publishes figures for: 22G1, 42G1, 45G1, L5G1, 22R1, 45R1 (payload and volume) and 22U1, 45U1
   (payload only). The source is Maersk's cargo weight limit FAQ (cited in the migration and in
   `docs/reference/verify_register.yaml`, GLOBAL-CONTAINER-CAPACITIES, to verify). The API says
   `capacity_source: "typical"`. No container record carries its own payload today, so
   `capacity_source: "container"` is reserved and never returned. Unknown is null and has no
   utilisation: a figure is never invented.
4. **Warnings**: `over_payload` (> 100 % of payload), `near_payload` (> 95 %), `over_volume`
   (> 100 %), `unassigned_packages` (shipment level), `missing_dimensions` (packages without
   dimensions or volume: the container's and line's volume is null, not a partial sum),
   `dg_mixed_classes` (two different IMDG class codes in one container: "check segregation"), and
   `missing_weight` (packages without a gross weight: the sum is understated). `missing_weight` is
   not in the ticket's list; an unweighed package would otherwise hide an overweight container.
   `reefer_mismatch` is not built: no product carries a temperature-controlled flag.
5. **CLP** is a compose document type (`ComposeDocType.CLP`, numbering series
   `container_load_plan`, `CLP/{fy}/{seq:4}`), registered as `SHIPPING_ADVICE` was (migration 0063):
   a `document_types` row and the document-type CHECK lists of `document_templates`,
   `generated_documents` and `template_buyer_variants`, extended from the live values. Generating
   it without a packing list is 409 `no_packing_list`. The document prints the same plan the
   endpoint returns (the loader calls the same function).

## Consequences

- Capacities are "typical": a carrier's own equipment can differ by a few hundred kg.
- The plan is recomputed each time; the generated CLP is a snapshot like every composed document.
