# P1-W1 · product-quality

*Branch `feat/product-quality` from main `6875a9f` (head migration 0057); merged with `merge/build-3` and re-chained. Migration `0071`
(down `0072`). ADRs 0133–0135.*

Build Map rows: 49 Specifications for certificates of analysis · 50 Product certificates and SDS
with expiry · 51 Approved suppliers per product · 71 Quality checks and certificates of analysis.
Screens: PRD-03e, PRD-03f, PRD-03g, PRD-06, QC-01, QC-02, PRN-17 (SCREEN_INVENTORY E, G, U).

## Scope

1. **Specifications** (`/products/{id}/specs`): one specification per product grade and version,
   with parameters (name, test method, unit, kind numeric/text, min/max with inclusivity, target,
   typical, rounding, accepted texts, required). Draft → active (one active per grade; activating
   a new version supersedes the old one, which ends the day before) → archived. An active or
   superseded version is frozen (inspections were judged against it).
2. **Certificates and SDS** (`/products/{id}/certificates`): typed records (Halal, kosher, GMP,
   ISO, organic, REACH registration, FDA registration, KC, CE, SDS, other) with issuer, number,
   scope, validity, file (a document) and computed status (active, expiring, expired, not yet
   valid). Expiry reminders on timers (60/30/7/0 days, tenant time zone) raise a task on the
   certificate and an event. Certificate types that rule packs ask for (HALAL, GMP_CERT,
   REACH_CONF, SDS, ...) count on a shipment's checklist when every product on the shipment holds a
   valid one.
3. **Approved suppliers** (`/products/{id}/suppliers`): supplier, their code and name for the
   product, last price (stored, or newer from a purchase order; hidden from roles that may not see
   costs), lead time, MOQ with unit, approval status and date, one preferred supplier.
4. **Inspections** (`/inspections`): QC record against a spec version, linked to a PO line,
   shipment line and optional lot / goods-receipt reference (plain UUIDs until buy-stock adds
   them). Results per parameter, pass/fail computed deterministically (`app/services/quality/`),
   complete (locks) and cancel (reason) by `PATCH`. A failed inspection can be accepted under a
   concession with a reason.
5. **Certificate of analysis**: new built-in compose template `COA`, generated from a completed
   inspection + its spec through `POST /documents/generate {type: COA, inspection_id}`; finalize,
   revise, versions as every generated document. Its document sits on the inspection's shipment
   (so a required CoA is satisfied when it is finalised).
6. **Supplier CoA**: link a received CoA document to an inspection; results typed by hand (manual
   twin) or read by AI (`POST /inspections/{id}/read-coa`, Document reading switch): values go to
   the document's fields through `DocumentFieldService.write_extracted` with evidence, then into
   the inspection's results marked for review; a person confirms each before completing.

## Tables (migration 0071)

`product_specs`, `product_spec_parameters`, `product_certificates`, `product_suppliers`,
`inspections`, `inspection_results` (all tenant RLS). Shared CHECK lists extended from the live
constraint: record subjects gain `inspection` and `product_certificate` (comments, file links,
interactions, outbound messages, message templates); compose types gain `COA` (templates,
generated documents); `generated_documents` gains `inspection_id`. Global registry: canonical
fields `coa.parameter`, `coa.method`, `coa.unit`, `coa.specification`, `coa.result` (row fields);
document types `KOSHER_CERT`, `ISO_CERT`, `ORGANIC_CERT`, `FDA_REG`, `CE_DOC` and the certificate
types the starter rule packs already name (`HALAL`, `GMP_CERT`, `REACH_CONF`, `KC_CERT`, `SDS`) so
files can carry those types; `COA.we_generate = true`.

## Seams for buy-stock

`inspections.lot_id` and `inspections.goods_receipt_id` are nullable UUIDs with no foreign key and
an index each; buy-stock's migration adds the foreign keys and its lot page lists
`GET /inspections?lot_id=`. A lot's QC status reads `InspectionService.latest_for_lot`.

## Tests

Unit: evaluation rules (parametrised boundaries, inclusivity, detection limits, rounding, units,
text), measures, certificate status/reminders, schemas, CoA view. Integration (Docker): RLS on
every new table, permissions per role, cost visibility, If-Match, Idempotency-Key, archive and 409s,
failure paths, migration CHECK composition, timers, shipment checklist coverage, compose CoA,
AI-read supplier CoA with the fake model. E2E: AI-off acceptance flow.
