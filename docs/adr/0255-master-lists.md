# 0255 · Master lists: one table for the workspace's own units, package types and places

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0006 (CHECKs, not enums), 0074 (archive, not delete), 0081 (`/master-lists`)
- Screens: SET-10 · Build Map: row 52

## Context

The global reference lists (UN/ECE Rec 20 units, Rec 21 package types, UN/LOCODE ports) don't
cover what a workspace really uses: a 50 kg bag, a wooden crate with a tare, an ICD or CFS that
has no UN/LOCODE. SET-10 lets a workspace add its own on top.

## Decision

1. **One tenant table** `master_list_entries` (forced RLS, versioned, archivable) with a `kind`
   discriminator (`unit | package_type | place`) and kind-specific nullable columns. CHECKs keep
   the other kinds' columns null and the kind's own required columns set. The URL segments the
   web app uses (`units | package_types | ports`) map to the singular server kinds.
2. **Codes never shadow standards.** `code` matches `^[A-Z0-9][A-Z0-9_-]{1,15}$`, is unique per
   tenant and kind among live entries (partial unique index) and must not equal a standard code
   of the kind (409 `code_is_standard`; 409 `code_taken` for a live duplicate, also on restore).
3. **Units** reuse `UnitKind`; `base_code` must be a standard unit of the same kind;
   `factor_to_base` is > 0 with up to 10 decimals. **Package types**: outer size > 0 and tare >= 0
   (all optional). **Places** need `country_code` and `place_kind`; `nearest_port` must be a
   UN/LOCODE in `reference.ports`. Fields of other kinds are refused (422 naming the field).
4. **Permissions**: read `trade:read`, write `settings:manage`; `include_archived` and restore
   need the archive-viewing permission like other records. Every write audits and appends an
   event (`master_list.created|updated|archived|restored`).
5. **Archive** always succeeds for now; 409 `in_use` arrives with the wave-2 ticket that makes
   the entries resolve in unit, package and place lookups.

## Amendment (#47, 2026-12-11): unit codes are at most 8 characters

Decision 2 is narrowed for **units only**: a custom unit code is at most 8 characters
(`^[A-Z0-9][A-Z0-9_-]{1,7}$`), because every record column a unit code is written to is
`String(8)` or wider. A longer `code` on `POST`/`PATCH /master-lists/units` is refused with 422,
`details.code = "unit_code_too_long"`, error `loc ["body","code"]`. Package types and places keep
the 16-character limit. `UnitCode` in `app/schemas/common.py` takes the same alphabet and length,
so custom units can be stored on records and convert exactly (`with_custom_units`,
`app/services/product_units.py`); archived units keep converting existing records but are refused
in new unit conversions (`unit_unknown`).

## Amendment (#894, 2026-12-11): package-type codes are at most 8 characters

Decision 2 is narrowed for **package types** too: a custom package-type code is at most 8
characters (`^[A-Z0-9][A-Z0-9_-]{1,7}$`), because the shipment columns a package type is written
to (`shipment_lines.package_type`, `packing_list_packages.package_type`) are `String(8)`. A longer
`code` on `POST`/`PATCH /master-lists/package_types` is refused with 422,
`details.code = "package_type_code_too_long"`, error `loc ["body","code"]`. Places keep the
16-character limit; package-type entries already stored with 9–16 characters stay readable but
can't be used on records. `PackageCode` (`app/schemas/product_catalog.py`,
`app/schemas/shipment.py`) takes the same alphabet and length, and migration 0890 widens
`product_packings.package_type`/`inner_package_type` to `String(8)`. A product packing accepts a
Rec 21 code or a live custom package type (a standard code always wins); an archived one stays
valid only on a packing that already stores it in that field (else 422 `package_type_unknown`).
A new packing in a custom type takes the type's tare (KGM only) and outer size (CMT) when it
gives none (`app/services/custom_package_types.py`); updates never auto-fill.

## Amendment (#896, 2026-12-11): archive and edit guards (decision 5 delivered)

Decision 5's `409 in_use` now applies, with `details = {"code": "in_use", "count": n}`. There are
two counts, both exact matches on the stored code in the tenant's own records (one row is one
reference). **Archiving** (`DELETE`) counts open work only (ADR 0074): lines of open quotations,
sales orders and purchase orders (units), and lines or packing-list rows of live shipments (units
and package types), and live shipments naming the place as receipt or delivery place. Master data
never blocks archiving, because archived codes stay valid on it (#47, #894). **Guarded edits**
(`PATCH`) count open work plus live master data (products, product units, packings, price-list
lines) and are refused with the same 409, which also lists `fields`, when the entry's `code`
changes, or for a unit its `base_code`, `factor_to_base` or `unit_kind` changes. Names, notes,
package size and tare, and the other place fields are never guarded. The `If-Match` check
(412/428) runs first. Code: `app/repositories/master_list_usage.py`, `guarded_changes` in
`app/services/master_list_service.py`.
