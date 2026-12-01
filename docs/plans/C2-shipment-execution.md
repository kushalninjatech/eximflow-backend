# C2 · Shipment execution (Build 2, `feat/shipment-execution`)

Phase C2's exit check (SCOPE_OF_WORK §8): *an FCL shipment booked, stuffed and sailed with every
step recorded by hand*, AI off. API_PLAN §7 (C2 rows) and §3's per-buyer document rules; checklist
§4.6. Everything below is part of the shipment aggregate and is written only by
`ShipmentCoordinator` (ADRs 0002, 0021): one proposal, one version, one audit entry, one event.
Other modules keep feeding the four status tracks with facts (ADRs 0071, 0072).

Migration `0052` (down `0040`). ADRs 0090–0093.

## Build list

| # | What | Endpoints (`/api/v1`) | Screens |
|---|---|---|---|
| 1 | Parties block on the shipment: forwarder, CHA, freight terms, insurance responsibility (defaults from the Incoterm at create); one cargo line | `GET/PATCH /shipments/{id}` (fields) · `GET /shipments/{id}/lines/{line_id}` | SHP-03b, SHP-04, SHP-05 |
| 2 | Booking roll-over (history kept, cut-offs moved, timers re-planned, planned SAILED/ARRIVED revised) and cancel with a reason | `POST …/bookings/{booking_id}/rollover` · `POST …/bookings/{booking_id}/cancel` | SHP-08, SHP-06 |
| 3 | Containers archived (409 `has_dependents` while cargo, packages or a VGM point at them); contents edited and removed; allocations can't exceed the cargo line | `DELETE …/containers/{container_id}` · `PATCH/DELETE …/contents/{content_id}` | SHP-09, SHP-10 |
| 4 | VGM per container, SOLAS method 1 or 2 (MSC.1/Circ.1475), signatory; the VGM declaration document through compose, one lineage per container | `POST …/containers/{container_id}/vgm` | SHP-12 |
| 5 | Packing-list builder: package ranges, marks, batches, pallets, net/gross per package, dimensions → CBM, totals with override; consistency with lines and container contents; finalize → PL document through compose | `GET/PUT /shipments/{id}/packing-list` · `POST …/packing-list/finalize` | SHP-11 |
| 6 | Transport documents (BL / AWB / CMR / CIM): draft → draft approved → issued → released; facts for the documents track (requirement status, `released` evidence) | `GET/POST …/transport-documents` · `GET/PATCH …/{transport_document_id}` · `POST …/approve-draft, /issue, /release` | SHP-14 |
| 7 | Milestones edited and removed, revision history (ETA revisions); manual requirements with owner and due date; shipment summary across tracks | `PATCH/DELETE …/milestones/{milestone_id}` · `POST …/requirements` · `PATCH …/requirements/{code}` · `GET …/summary` | SHP-15, DOC-12, SHP-03, SHP-03a |
| 8 | Per-buyer document rules (originals/copies, wording, legalisation, labelling, conditions) feeding the rule-pack engine for that buyer's shipments | `GET/POST /parties/{id}/document-requirements` · `PATCH/DELETE …/{document_requirement_id}` | PTY-03f, PTY-08 |

## Tables (migration 0052, forced RLS)

New: `booking_rollovers`, `milestone_revisions`, `vgm_declarations`, `packing_lists`,
`packing_list_packages`, `transport_documents`, `party_document_requirements`.
Changed: `shipments` (forwarder, CHA, freight terms, insurance responsibility), `bookings`
(cancel reason/time), `containers` (`archived_at`; container numbers unique among live ones),
`shipment_doc_requirements` (manual rows, owner, due date, note, buyer instructions).

## Decisions (ADRs)

- 0090 — shipment execution inside the aggregate: parties block and Incoterm defaults, roll-over
  history, container archive rules and allocation limits, milestone revisions, transport documents
  as facts (not record subjects: their history is the shipment's; their numbers lead to it).
- 0091 — VGM per container (SOLAS VI/2, MSC.1/Circ.1475): methods, validation, signatory, one
  document lineage per container through compose; `VGM_SUBMITTED` when every container's VGM is
  submitted; the VGM requirement is the worst of the containers.
- 0092 — packing-list builder: package rows, derived totals and overrides, blocking consistency
  checks at finalize, PL document through compose.
- 0093 — manual and per-buyer document requirements: manual rows survive recomputation; buyer rules
  are one more rule pack (`buyer`) for that customer's shipments, refreshed on change.

## Seams for other engineers

- `DocumentService.store_generated` takes an optional explicit lineage (`GeneratedFile.lineage_document_id`,
  `own_lineage`) so one subject can hold several documents of a type (VGM per container).
- `ComposeService.generate(..., container=ContainerScope)` drafts a document for one container;
  `MasterSnapshot` gains `packages`, `packing_totals` and `vgm` (empty by default).
- `TrackFacts.transport_released` (documents `released` evidence); `DocumentFact.id` may be `None`
  (a transport document recorded without a file).
- Party archive dependents also count shipments where the party is forwarder or CHA.

## Acceptance (C2 exit, AI off, over HTTP)

`tests/integration/e2e/test_c2_shipment_execution.py`: FCL shipment from a sales order → booking +
cut-offs → roll-over once → two containers with contents → packing list built and finalized (PL
document) → VGM for each container (VGM documents) → BL draft recorded → approved → issued →
sailed milestone; summary and tracks checked at each step; a buyer document requirement shows on
the checklist.

## Status

Built: all of the above. Tests: 141 hermetic (pure modules, schemas, endpoints without a
database, compose rendering) and 67 Docker integration tests in `tests/integration/execution/`
(every endpoint over HTTP with roles, If-Match, idempotency, archive/409s, RLS isolation of every
0052 table, the 0052 downgrade with data) plus the acceptance e2e. The e2e found that a
container-scoped VGM document must keep every container in the snapshot and print its own under
`vgm.*` fields, or the document check reads it as the shipment's whole container list (fixed,
ADR 0091 §2).

Build 2 integration (merge of `merge/build-2`): migration 0052 re-chained onto 0051 and extends
the live `rules_source` CHECK; the packing-list builder uses products-pricing's packings
(suggestions, fill from a packing); SHP-13 sends the SI to the forwarder through `POST /messages`
(`POST /shipments/{id}/send-shipping-instructions`); a revised per-container VGM document keeps
its declaration.
