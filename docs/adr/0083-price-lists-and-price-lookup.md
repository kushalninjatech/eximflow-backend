# 0083 · Price lists and the price lookup

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0023 (commercial arithmetic), 0024 (commercial documents), 0025 (cost visibility),
  0074 (archive), 0075 (record framework)

## Context

PRL-01..04 keep the prices a company offers (per currency, Incoterm basis and validity, for
everyone, for some countries or for named buyers, with quantity breaks), and QUO-02 pre-fills a
quotation line from them. The lookup must be deterministic and say why it chose a price: a
salesperson must be able to defend it to the buyer, and a wrong price is money.

## Decision

1. **Tables**: `price_lists` (ref `PRL-0001` from the numbering series `price_list`; name;
   status draft/active/inactive; currency; optional Incoterm + place; `valid_from`/`valid_to`
   inclusive, open ends allowed; `countries`; notes; `cloned_from_id`), `price_list_buyers`,
   `price_list_lines` (product, optional packing, Rec 20 unit, MOQ, unit price; one line per
   product + packing + unit, `NULLS NOT DISTINCT`), `price_list_breaks` (from `min_quantity` up,
   `unit_price`). Prices are unit prices: 4 decimals, never rounded to the minor unit
   (ADR 0023 §1). A list is a record subject `price_list` (comments, files, tasks, history,
   lookup and search by ref and name).
2. **Permissions**: price lists are master data and prices to customers (visible to every reader,
   ADR 0025): `master:read` reads and looks up, `master:write` changes (owner, admin, sales,
   operations, purchasing). Finance and viewers read only.
3. **Lifecycle**: a list is created as a draft; `PATCH {status: active}` needs at least one line
   (409 `price_list_empty`); the currency changes only while it has no lines (409
   `currency_has_lines`: clone it instead). `DELETE` archives (no record references a list by id:
   a quotation keeps its own price and source text), archived lists price nothing and refuse
   writes (409 `subject_archived`), owners and admins restore. Every write takes `If-Match`.
4. **Grid save** (`PUT …/lines`) replaces every line in one transaction after validating the
   whole grid: products and packings of this workspace, live, the packing of that product, the
   unit convertible to the product's unit (ADR 0082), no duplicate line, breaks above the MOQ and
   unique. The history entry names each changed line (`line.<sku>[/<packing>]/<unit>`, at most
   200, then a count).
5. **Bulk change** (`POST …/bulk-update`): percent or amount, on all lines or those of given
   products, lines or a category, breaks included by default, rounded to a step half up / up /
   down (default: 4 decimals half up). `preview: true` returns old and new prices without saving
   and without `If-Match`; applying needs it. A change that makes any price negative is refused.
6. **Clone** (`POST …/clone`, `Idempotency-Key`): a new draft with the lines of live products and
   packings; into another currency it needs `exchange_rate` (refused without, and refused when the
   currency doesn't change), prices converted and rounded as asked. No FX table is read: the
   person states the rate (the FX module owns rates, money-india).
7. **Lookup** (`GET /price-lists/lookup?product=&buyer=&date=&qty=&unit=&packing=&currency=&incoterm=`),
   pure rules in `app/services/price_lookup.py`:
   - eligible: list active; valid on the date; covers the buyer (named → `buyer`, buyer's
     country listed → `country`, neither named → `general`; without a buyer only general lists);
     currency/Incoterm equal when asked; the line for the asked packing or for none; the asked
     unit converts to the line's; the quantity reaches the MOQ;
   - winner by `(scope, packing exact, unit exact, valid_from, created_at, id)`, highest first: the
     most specific and most recent agreement wins **even when an older or more general one is
     cheaper**; the id makes ties impossible;
   - price: the largest break not above the quantity (in the line's unit), else the base price;
     also per the asked unit when it differs;
   - the answer lists every list with a line for the product: the match, the outranked ones and
     why each other one doesn't apply (`not_active`, `not_valid_on_date`, `buyer_not_covered`,
     `currency_mismatch`, `incoterm_mismatch`, `packing_mismatch`, `unit_not_convertible`,
     `below_moq`), plus a one-line explanation and a `source_ref` a quotation line can store.
   No match is a 200 with `found: false`. An archived product is 409; an unknown buyer 404.

## Consequences

- Quotations record where a price came from with `price_source`/`price_source_ref` (ADR 0024
  §5). The value `price_list` for `price_source` belongs to the sales module (`PriceSource` and
  its CHECK); until it lands a quotation stores the lookup's `source_ref` with `manual`.
- The coverage script maps `GET /price-lists/lookup` to the `/price-lists/{id}` row as well (a
  literal segment matches `{id}`), so the route carries both rows' screens, as
  `/shipments/timeline` does.
