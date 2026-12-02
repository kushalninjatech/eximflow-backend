# 0135 · Quality checks, the certificate of analysis we issue, and reading a supplier's CoA

- Status: accepted
- Date: 2026-12-02
- Implements: Build Map row 71 (quality checks and certificates of analysis); QC-01, QC-02,
  PRN-17; CORE_PRODUCT_CHECKLIST §4.5
- Extends: ADRs 0031 (evidence), 0046 (reading), 0052, 0053, 0095 (compose, finalize, revise),
  0080 (switches), 0133, 0134

## Decision

1. **Inspections** (`inspections`, `inspection_results`; ref `QC/{fy}/{seq:4}`): a quality check
   of one batch of one product against **one spec version** (active or superseded; a draft is 422;
   without `spec_id` the version in force on `inspected_on` is used, the product's own grade first).
   - Type (incoming, pre-shipment, production, retest), results source (own lab, third party,
     supplier CoA), agency (a party), batch, manufacture and expiry dates, quantity with unit,
     sample reference, notes.
   - **Links:** a purchase-order line and a shipment line (their header is taken from the line;
     the goods on the line must be this product), and the stock module's **lot and goods receipt
     as plain UUIDs** (indexed, no foreign key) so buy-stock plugs in by adding the keys and
     listing `GET /inspections?lot_id=`; `InspectionService.latest_for_lot` gives a lot's QC
     status. Line links are `ON DELETE SET NULL` because orders replace their lines on edit; the
     header links stay.
   - A transaction: cancelled with a reason, never archived. Audited on the inspection subject.
2. **Results** are upserted per parameter by `PATCH` (`result: null` removes one) and judged by ADR
   0133's rules; the outcome is kept current. `status: completed` locks results and outcome; it
   needs at least one result and no AI-read value waiting for a person. A completed check still
   takes a **disposition** (accepted, rejected, on hold) and notes; accepting goods that didn't
   pass needs a reason (a concession, 422 without).
3. **The certificate of analysis we issue is a compose document** (`ComposeDocType.COA`, built-in
   template `coa.html.j2`, numbering `COA/{fy}/{seq:4}`), generated with
   `POST /documents/generate {type: COA, inspection_id}` and finalised, revised and versioned like
   every generated document (ADR 0095).
   - Only from a completed inspection that passed, or whose failed goods were accepted under a
     concession (the concession prints). 409 otherwise.
   - The data is master data only: the product, the spec version and every required parameter with
     its printed limits, the results and conformity, batch details, the lab. The issuer is our
     company; the shipment's customer is named when the inspection is on a shipment.
   - Its words come from the label catalog (section `coa`, ADR 0124), so it prints in the
     template's language; conformity words and the conclusion are catalog keys the data picks.
   - It is part of the agreement check (ADR 0052): product, batch and each row's parameter,
     specification and result must print exactly, so a workspace template can't drop or change a
     result. Through the data editor (ADR 0095) the rows, outcome and concession can't be
     overridden: fix the inspection.
   - `generated_documents.inspection_id` is a new subject (the `has_subject` CHECK is extended from
     the live definition). The document has **its own lineage per inspection** (like a container's
     VGM, ADR 0091) and sits on the inspection's shipment when there is one, so a rule that requires
     a CoA is satisfied once it is finalised; without a shipment it has no trade subject
     (`store_generated` accepts an own-lineage document without one). Its document check runs the
     pure engine (no shipment discrepancies). Drafting is serialised per inspection (advisory
     lock), so one inspection keeps one lineage and number.
   - Revising passes every subject back to the loader (a gap that also affected quotations and
     supplier POs, fixed here).
4. **A supplier's CoA** is a received document (type `COA` or `INSP`) linked to the inspection.
   - **Manual path:** the results are typed into the inspection (`PATCH`), compared with the spec
     as above.
   - **AI path** (`POST /inspections/{id}/read-coa`, behind Document reading, 409
     `ai_feature_disabled` when off): a quarantined reader (`coa_reading` task, prompt v1, fast
     tier, no tools) reads the pages' text; our product and parameter names are trusted prompt
     variables. Every value comes back with an exact quote and page and is written to the
     document's fields only through `DocumentFieldService.write_extracted` (new canonical row
     fields `coa.parameter`, `coa.method`, `coa.unit`, `coa.specification`, `coa.result`; header
     values use the existing `analysis.*` and `certificate.*` keys). Boxes come only from matching
     the quote; nothing auto-accepts (no calibrated threshold).
   - The document's results rows are then matched to the spec's parameters deterministically by
     name (ignoring case, spacing and punctuation), else by the reader's suggestion only when it
     names a parameter on our list; each parameter once. Matched results enter the inspection as
     `source: ai`, linked to the document field (the evidence), **needing review**. A person
     confirms (`confirmed: true`) or corrects the value (it becomes theirs, still linked). Results
     a person typed or checked are never overwritten; values a person confirmed on the document
     itself come in as `source: document` without review.
   - The read runs inside the request, like freight-quote reading (ADR 0057): an interactive,
     bounded call. Unreadable output is 422 and changes nothing; a document without page text yet
     is 409.

## Consequences

- QC-02 shows spec vs results from `GET /inspections/{id}`; the PDF is the generated CoA.
- Buy-stock adds foreign keys on `lot_id` / `goods_receipt_id` and may create inspections from a
  goods receipt; nothing here needs to change.
