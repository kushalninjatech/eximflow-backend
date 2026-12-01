# 0082 · Product master: customs fields, classifications per country, units, packings

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0003 (packs), 0012 (pack framework), 0017 (reference data), 0074 (archive), 0075
  (record framework)

## Context

PRD-03a/b/c/d/h and PRD-04 need a product record that customs, costing, documents and the
packing-list builder can rely on: what customs call it, its tariff codes in each country it is
shipped from or to, how it converts between units, how it is packed, and what buyers paid for it.
Before this a product had one `hs_code`, a free-text `default_packing` and no conversions.

## Decision

1. **Fields** on `products`: `customs_description`, `technical_name`, `cas_number` (CAS Registry
   Number, check digit validated by `app/validators/cas.py`: weighted sum mod 10 as cas.org
   documents; python-stdnum is the test oracle per ADR 0011) and `grade`; `variant_of_id` records
   the lineage of `POST /products/{id}/duplicate`. **Images are files** on the product through the
   record framework (`POST /files`, subject `product`); the product detail lists the linked image
   files (PNG/JPEG/TIFF), oldest link first. No image table.
2. **Board**: `GET /products?group_by=category|hs_chapter|dg|origin_country[&show_empty]` returns
   counts and the first 20 products per group, like parties (ADR 0078 §5); the list endpoint
   gains `hs_chapter` and `origin_country` filters (`none` for missing values) so a group's
   `next_cursor` continues on the plain list.
3. **Duplicate as a variant** copies master fields, DG details, classifications, unit
   conversions and live packings, never files, comments or price-list lines (they describe the
   original). It accepts `Idempotency-Key`; an archived product may be duplicated.
4. **Classifications** (`product_classifications`, one row per product and country):
   `export_code` and/or `import_code`, each validated by **that country's pack** for that
   direction (`CountryPack.validate_tariff_code`: digit counts and chapters, e.g. IN ITC-HS 8, US
   HTSUS 10 import / Schedule B 10 export, EU TARIC 10 import / CN 8 export). Codes are stored as
   digits; reads add the formatted code, the schedule name, the HS-6 root, our reference tariff
   line when we hold it, a warning when the code doesn't start with the product's HS-6, and pack
   data for the export code on a date (ADR 0084). `PUT` creates without `If-Match` (201) and
   replaces with it (200, 428 without, 412 stale); an `If-Match` for a row that isn't there is 412.
5. **Units** (`product_units`): conversions to the product's own unit, replaced as a set by
   `PUT /products/{id}/units` with the **product's** `If-Match` (they are part of the product; the
   product version moves). Units come from the UN/ECE Rec 20 reference table; units of the same
   kind with SI factors (TNE for a KGM product) are fixed: the factor is filled in, and a typed
   one must match. Typed units of one kind must agree with each other. Conversion chains through
   one typed unit (a piece-sold product with a kg weight converts tonnes). A conversion a live
   packing counts in can't be removed (409 `unit_in_use`).
6. **Packings** (`product_packings`, archived not deleted): Rec 21 package type (and optional
   inner packs), quantity per package in a unit that converts to the product's, net/tare/gross
   per package (any two give the third; three must agree; KGM by default), outer dimensions
   (CMT by default) → `volume_cbm` (6 decimals), packages per pallet, packages per ISO 6346
   container type. One default per product (partial unique index); the first packing becomes
   the default. `DELETE` archives and is refused (409 `has_dependents`) while a live price list
   has a line for it.
7. **Packing-list seam**: `app/services/packing_math.plan_packing(spec, quantity)` (pure) and
   `ProductCatalogService.plan_packing(product_id, packing_id, quantity, unit)` return packages
   (full and the part-filled last one), net weight (proportional), gross weight (net + tare per
   package), volume, pallets and containers. C2's packing-list builder calls them; there is no
   route for it yet.
8. **Price history** (`GET /products/{id}/price-history`): quotation lines (not drafts unless
   asked; superseded revisions were sent, so they count) and sales-order lines (not cancelled)
   of the product, newest first (keyset on time and line id), with a per-buyer, currency and unit
   summary (count, min, max, latest). Prices to customers only (ADR 0025); needs `master:read`
   and `trade:read`.
9. **History and permissions**: every sub-resource write is audited on the product
   (`classification.<country>.<field>`, `units`, `packing.<id>.<field>`) with a `product.*`
   event, refused while the product is archived (409 `subject_archived`), `master:write` to
   change, `master:read` to read.

## Consequences

- Archiving a product is still blocked only by open orders and live shipments (ADR 0074 §3): an
  active price list doesn't block it, and the lookup refuses an archived product (409).
- `default_packing` (text) stays for now; documents can move to the default packing record when
  the packing-list builder lands.
