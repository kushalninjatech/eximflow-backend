# 0091 · VGM per container: SOLAS methods, validation, one document lineage per container

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0052/0053 (compose, finalize through Approvals), 0030 (document versions), 0090
- Sources (checked 2026-12-01): IMO MSC.1/Circ.1475 "Guidelines regarding the verified gross mass
  of a container carrying cargo" (9 June 2014), §§2.1.6, 2.1.13, 5.1-5.1.3, 6.1-6.3.2, 7.1, 10.1,
  12.1; SOLAS VI/2 as amended by MSC.380(94)

## Context

SHP-12 records the verified gross mass of each packed container and produces the VGM
declaration. Containers had `vgm_weight`/`vgm_method` columns anyone could type; the compose
engine drew one VGM document per shipment, so a second container's VGM would have become a new
version of the first one's document.

## Decision

1. `POST /shipments/{id}/containers/{container_id}/vgm {method, mass_unit, weights, signatory,
   weighing details, submitted_at}` validates and computes the declaration (pure,
   `app/services/shipments/vgm.py`):
   - **Method 1** (§5.1.1, weighed packed and sealed container): the weighed figure is the VGM.
     Tare + contents (+ packing) is computed when known and returned as `expected_gross_mass` and
     `difference` for the person to see — never applied: accuracy standards are the State's (§7.1).
   - **Method 2** (§5.1.2): packages and cargo items with their packing, plus pallets/dunnage/
     securing material, plus the container's tare. Tare defaults to the container's marked tare
     (§12.1), cargo to the gross weights of its contents. A figure given with method 2 must equal
     the sum (422 `vgm_sum_mismatch`). The competent authority's approval reference of the
     shipper's method (§5.1.2.3) can be recorded.
   - Always: above the tare (422 `vgm_not_above_tare`), never above the CSC plate's maximum gross
     mass when given (422 `vgm_exceeds_max_gross`, §10.1 / SOLAS VI/5); the container needs its
     number (409 `container_number_required`); times can't be in the future.
   - The signatory is a person duly authorised by the shipper (§6.2): name and position. The
     document prints the name in capitals (which the guidelines accept in place of a signature)
     and states that the mass is the "VERIFIED GROSS MASS" (§6.1). kg or lb: the guidelines don't
     prescribe a unit.
2. **One document lineage per container.** `ComposeService.generate(…, container=ContainerScope)`
   adds the declaration to the snapshot (`MasterSnapshot.vgm`; the snapshot keeps every container,
   which is master data for the document check), prints that one container under `vgm.*` fields
   (never `containers.N.*`, which the check reads as the shipment's whole container list), keeps
   the container's VGM number across versions and stores through
   `DocumentService.store_generated` with `own_lineage` (the container's previous VGM document, or
   a new lineage). The document goes to Approvals like every drafted document (ADR 0053). Once a
   shipment has per-container declarations, a shipment-wide `POST /documents/generate {type: VGM}`
   is refused (409 `vgm_per_container`) so the two never share a lineage.
3. `vgm_declarations` keeps every declaration (superseded ones with `superseded_at`); the current
   one is on the container read (`vgm_declaration`) and copies VGM, method, tare (when the
   container had none), cargo (method 2) and `vgm_submitted_at` onto the container, converting to
   the container's weight unit.
4. **The VGM cut-off is done when every live container's VGM was sent** (`submitted_at` on each
   current declaration): the coordinator records `VGM_SUBMITTED` (source system, the latest
   submission time) once, which stops its reminders (ADR 0022). Declaring is not sending: there
   is no SOLAS deadline (§6.3.2), the carrier sets it.
5. **The VGM requirement is the worst container.** When VGM is declared per container, the
   checklist's VGM status is the least advanced of the live containers' current VGM documents (a
   container without one keeps it missing); otherwise the existing best-of-type rule applies.

## Consequences

- `GeneratedFile` gained `own_lineage`/`lineage_document_id` (default off: every other drafted
  document behaves as before).
- National accuracy tolerances are deliberately not encoded (§7.1): the guidelines leave them to
  each State. A jurisdiction that wants a tolerance warning adds it to its country pack.
