# 0360 · Package labels from the packing list: the LABELS document

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0092 (packing list), 0093 (buyer document rules), 0124 (compose document types)
- Screens: PRN-19, SHP-03e · Build Map: BM-105

## Context

Every carton, drum and pallet needs a label, and buyers often prescribe the text (`labelling` on
the party document requirement). People make labels in Word today.

## Decision

1. **A compose document type `LABELS`** (migration 0441: `document_types` row and the shared
   `document_type_code` CHECK lists, extended from the live values; numbering series
   `package_labels`, `LBL-{yy}-{seq:4}`), drafted from the shipment's latest packing list through
   `POST /documents/generate` and its preview. No packing list: 409 `no_packing_list`.
2. **Content.** Per label: shipping marks (the packing row's own marks, else the cargo line's
   marks, else the packing list's), `n / N` (N is every package of the list, also when a range is
   asked for), consignee name and destination (port, place of delivery), the line's description,
   batch, net and gross weight per package in KG, and for dangerous goods the text
   `UN<number> <proper shipping name> CLASS <class>`. **Hazard pictograms are out of scope**:
   physical DG labels are bought pre-printed; the text line is a cross-check only.
3. **`options`** (optional, LABELS only; 422 `options_not_supported` on any other type; unknown
   keys 422): `per` (`package` or `pallet`), `labels_per_page` (1, 2, 4, 6, 8; default 4),
   `page_size` (`A4` or `100x150mm`), `package_range` (`1-20,25,30-35`; unusable: 422
   `package_range_invalid`). More than 2,000 labels: 422 `labels_too_many`, checked before
   anything is expanded. `per: pallet` makes one label per distinct `pallet_no` with the package
   ranges it holds and the summed weights; packages without a pallet keep their own label.
4. **Buyer labelling.** The buyer's `labelling` text prints as an extra block on every label, as
   data (HTML-escaped, never template source). The rule for document type `LABELS` wins; else the
   first live rule of the buyer (by document type code) that has labelling text.
5. **Paper.** A4 sheets with a fixed grid per `labels_per_page`, or one `100x150mm` page per label
   (thermal printers), both through CSS `@page size`, which the pinned WeasyPrint renders (tested
   on the PDF: page counts and page sizes).

## Not decided here

Barcodes and GS1 SSCC, printer integrations, hazard pictograms, translated label wording beyond the
catalog (`t.labels.*`).

## Review round

- The label's description is the product's customs description when it has one, else the packing list's description.
- A label never loses text to its box. When the longest label's text would not fit the requested labels per A4 sheet, the sheet steps up to the next larger label size (8 to 6 to 4 to 2 to 1). One label per page (A4 or 100x150mm) has a minimum height, so very long text flows on to the next page instead of being cut off.
- A `package_range` must name only packages on the packing list (`1-5,40-50` on a 30-package list is `package_range_invalid`), and text over 200 characters gets the same code. An empty string means all packages.
- The buyer's labelling falls back to the packing list's own rule before any other document's rule.
