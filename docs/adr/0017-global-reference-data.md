# 0017 · Global reference data: owner-loaded, app read-only, public and cacheable

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0003 (global scope), ADR 0006 (database conventions)
- Amends: BUILD_PROMPT §4 "Seed reference data" (adds Rec 20/21 units and packages, ISO 6346 container types; drops the India-only "CHA-relevant codes", which belong to the `IN` pack)

## Context

Every module needs the same lookups: countries, currencies, UN/LOCODE ports, Incoterms, units, package and container types, IMDG classes and the HS structure. They are the same for every tenant and every cell, change a few times a year, and must never be edited from a request.

## Decision

1. **Global tables, no `tenant_id`, no RLS.** `countries`, `currencies`, `ports`, `incoterms`, `units`, `package_types`, `container_types`, `imdg_classes`, `hs_sections`, `hs_chapters`, `hs_headings` (migration `0002`). Natural codes are the primary keys (ISO alpha-2, ISO 4217, UN/LOCODE, Rec 20/21, ISO 6346, HS digits), so other tables reference them by code without joins.
2. **The app role may only `SELECT`** (`reference_table_sql`). Writes happen only as the owner role.
3. **Rows are not migration data.** Migration `0002` creates empty tables; `uv run python -m app.seed reference` loads the CSVs in `app/seed/reference/` with an idempotent upsert by primary key (`ON CONFLICT … DO UPDATE … WHERE row IS DISTINCT FROM excluded`). A re-run reports every row as unchanged. Every file is validated (typed row models, duplicate keys, cross-file references) before anything is written, all in one transaction. Each cell runs the command after `make migrate`.
4. **A reload never deletes.** A code that disappears from a source stays in the table, because tenant data may reference it. Retiring a code is a deliberate migration.
5. **The read API is public for now**: `/api/v1/reference/*` needs no auth and sends `Cache-Control: public, max-age=86400` on success (never on errors). Reference data is the same for every tenant, so this leaks nothing tenant-specific. If a licence condition later requires it (ADR 0018), the router gets an auth dependency without changing the paths.
6. **Search** on ports uses an ASCII-folded name column (`name_ascii`, pg_trgm GIN index) plus a UN/LOCODE prefix match; on HS, a code prefix or a description substring (trigram indexes). Lists that can grow (ports, HS) use the shared keyset cursor (`app/core/pagination.py`); HS pages over a `UNION ALL` of the three levels ordered by (level, code). Short lists (countries, currencies, Incoterms, units, packages, containers, IMDG) return whole arrays.
7. **Value sets** (port functions, Incoterm scope and place type, unit kinds, container groups, HS levels) are `StrEnum`s in `app/core/reference_constants.py`, mirrored by `CHECK` constraints (ADR 0006).

## Consequences

- A fresh environment has empty reference tables until the seed command runs; integration tests load them once per session.
- National tariff lines (8–10 digits) are not here; they belong to country packs (`tariff_codes` keyed by schedule, ADR 0003).
- The rebuild script `scripts/reference/build_reference_data.py` regenerates the source-derived files; hand-authored files are edited directly. Every source and licence is in `docs/reference/DATA_SOURCES.md`.
