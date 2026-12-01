# C1 · Products and pricing

Screens: PRD-01–05, PRL-01–04, QUO-02 (price pre-fill). API_PLAN §4 (C1 rows; specs and suppliers
are P1). Checklist §4.3. Decisions: ADR 0082 (product master: fields, classifications per pack,
units, packings), 0083 (price lists and the price lookup), 0084 (national tariff reference and pack
tariff data). Migration `0050` (down `0056` after the Build 2 re-chain; `0040` on the branch). Paths follow ADR 0081.

## Scope

1. **Product fields** the screens show: customs description, technical name, CAS no. (check digit,
   `app/validators/cas.py`), grade, `variant_of_id`; images are files on the product (record
   framework, `POST /files` with `subject_type=product`); the detail lists the image files.
   `GET /products?group_by=category|hs_chapter|dg|origin_country[&show_empty]` returns a board.
   `POST /products/{product_id}/duplicate` copies the product (new SKU) with its DG data,
   classifications, units and packings, recording the lineage.
2. **Classifications** `GET/PUT /products/{product_id}/classifications/{country}` (+ `GET
   …/classifications`): national export/import tariff codes validated by that country's pack (digit
   count, chapter), with the pack's export policy and incentive rates for the code on a date
   (effective-dated pack data, `app/packs/tariff.py` + `app/packs/in_/tariff.py`).
3. **Units and packings.** `GET/PUT /products/{product_id}/units`: conversions to the product's unit
   (UN/ECE Rec 20 units from reference data; fixed SI factors enforced). `GET/POST
   /products/{product_id}/packings`, `GET/PATCH/DELETE …/{packing_id}`: package type (Rec 21),
   quantity per package, inner packs, net/tare/gross, dimensions → CBM, per pallet, per container
   type. Seam for the packing-list builder: `app/services/packing_math.plan_packing` (pure) and
   `ProductCatalogService.plan_packing(product_id, packing_id, quantity, unit)`.
4. **Price history** `GET /products/{product_id}/price-history`: quotation (sent onwards) and sales
   order (not cancelled) lines of the product by buyer, newest first, with a per-buyer summary.
5. **National tariff reference** `GET /reference/tariff/{country}?q=`: global `tariff_lines` table
   loaded by `python -m app.seed reference`; a verified IN ITC-HS sample (the full schedule is not
   redistributed; DATA_SOURCES.md says why).
6. **Price lists** (record subject `price_list`): CRUD + restore, `PUT …/lines` (grid save with
   quantity breaks), `POST …/bulk-update` (percent/amount, rounding, preview), `POST …/clone`
   (currency change needs a rate), `GET /price-lists/lookup?product=&buyer=&date=&qty=` (buyer list
   beats country list beats general; validity; MOQ and breaks; currency/Incoterm; deterministic
   tie-breaks; explains the match and every candidate).

## Tables (migration 0050)

`product_classifications`, `product_units`, `product_packings`, `price_lists`,
`price_list_buyers`, `price_list_lines`, `price_list_breaks` (tenant, forced RLS);
`tariff_lines` (global reference, read-only for the app). `products` gains the new fields; the
record-framework subject CHECKs gain `price_list` (derived from the live constraint, so parallel
branches adding other subjects merge cleanly).

## Acceptance (AI off, over HTTP)

`tests/integration/e2e/test_products_pricing_acceptance.py`: product with an IN classification,
units and two packings → general and buyer-specific price lists with quantity breaks → lookup
returns the right price for buyer/date/qty (the general list for another buyer) → clone +
bulk-update → a quotation for the product shows in price history.

## Built

- `products`: new fields, `group_by` board (+ `hs_chapter`, `origin_country` filters), detail with
  image files, `POST /products/{product_id}/duplicate` (idempotent).
- `GET /products/{product_id}/classifications`, `GET/PUT …/{country}` (201 create / 200 replace
  with `If-Match`; `?date=` for pack data).
- `GET/PUT /products/{product_id}/units`; `GET/POST /products/{product_id}/packings`,
  `GET/PATCH/DELETE …/{packing_id}`; `ProductCatalogService.plan_packing` (no route).
- `GET /products/{product_id}/price-history`; `GET /reference/tariff/{country}`.
- `GET/POST /price-lists`, `GET /price-lists/lookup`, `GET/PATCH/DELETE /price-lists/{price_list_id}`,
  `POST …/restore`, `PUT …/lines`, `POST …/bulk-update`, `POST …/clone`.
- Record framework: subject `price_list` (comments, files, tasks, history, lookup, search) and
  export resource `price_lists`; products export gains the customs fields.

## Acceptance (evidence)

- `tests/integration/e2e/test_products_pricing_acceptance.py`: the flow above over HTTP with the
  workspace AI switch off; asserts no `ai_runs` row for the workspace and that another workspace
  sees nothing.
- `tests/integration/products/` (classifications, units/packings + packing plan, price lists,
  lookup, price history, exports, RLS on all seven tables, roles, `If-Match` 428/412,
  idempotent replays, archive/restore and 409s), `tests/integration/reference/test_tariff_api.py`,
  migration round trip and `alembic check` (`tests/integration/test_migrations.py`).
- Unit: `tests/services/test_{product_units,packing_math,price_list_math,price_lookup}.py`,
  `tests/packs/test_tariff_data.py`, `tests/validators/test_cas.py` (python-stdnum oracle),
  `tests/api/test_products_pricing_endpoints.py`, `tests/schemas/test_products_pricing_schemas.py`,
  `tests/seed/test_reference_files.py`.
- Coverage of the new services, repositories and endpoints: 96 % (measured with greenlet
  concurrency; SQLAlchemy's async layer switches greenlets).

## Not in C1

Specifications and approved suppliers (P1), certificates with expiry (P1, via files), the full
ITC-HS schedule and Schedule 2 regulated entries (licence/data load), drawback rates.
