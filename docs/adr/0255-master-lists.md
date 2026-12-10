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
