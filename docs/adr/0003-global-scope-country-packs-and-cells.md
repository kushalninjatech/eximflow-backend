# 0003 · Global scope: country packs, both trade directions, regional cells

- Status: accepted
- Date: 2026-12-01
- Overrides: BUILD_PROMPT §1.1 "Exports first", India-only assumptions in §1.3, §3.3, §4, §8.10, §12, §13

## Context

EximFlow targets importers and exporters worldwide: India, UAE and the GCC, the EU, Africa, East/South-East Asia, Mexico, the US, Canada and beyond. The brief and `schema_v0.sql` hard-code India (ICEGATE shipping bill/LEO, e-BRC, RoDTEP, GSTIN/IEC, April–March financial year, ap-south-1).

## Decision

### 1. Country packs

The core knows only generic concepts. Everything jurisdiction-specific lives in a **country pack**: `app/packs/<iso2>/` (code) + versioned data rows (rules), registered in a `CountryPack` registry.

| Generic core concept | India pack example | US example | EU example |
|---|---|---|---|
| `customs_declarations` (export or import) | Shipping bill, LEO | EEI/AES filing, ITN | Export declaration, MRN, EAD |
| `tax_ids` (typed, validated) | GSTIN, IEC, PAN | EIN | EORI, VAT |
| `incentive_programs` / `incentive_claims` | RoDTEP, drawback, IGST refund | drawback | inward processing |
| `realisation_records` | FIRA, e-BRC | — | — |
| `tariff_schedule` (national digits over HS-6) | ITC-HS 8 | HTS 10 / Schedule B | CN 8 / TARIC 10 |
| fiscal year, numbering defaults | Apr–Mar | Jan–Dec | Jan–Dec |

A pack provides: validators (tax ids, national tariff codes), document requirement rules (export and import side), declaration schema (JSON Schema for `customs_declarations.data`), government workflow (always manual/broker-mediated, drafted, never auto-filed), check rules, seed reference data, and the copy for its terms.

**Default pack (`packs/_global`)** works for any country on day one: HS-6, Incoterms 2020, commercial invoice, packing list, non-preferential CoO, BL/AWB, insurance, LC (UCP 600). Deep packs are added by priority. Pack rules can be drafted with AI help at design time but must be reviewed by a person and cite their source; at runtime required documents still come only from the rule engine.

Initial pack order (content work, not architecture): `_global` → `IN` → `AE` → `EU` (one pack for the customs union + member-state overrides) → `US` → `CA` → `MX` → `CN`, `VN`, `ID`, `TH`, `BD`, `KR`, `JP` → `ZA`, `KE`, `NG`, `EG`, `MA`. Destination-side rules (what the importing country requires) come from the destination's pack.

### 2. Both directions

`trade_direction` (`export` | `import`) is on orders, shipments, declarations and rules from the first migration. A tenant can be an exporter, an importer, or both. Export workflows are built first because the UI prototype is export-shaped; import workflows reuse the same tables.

### 3. Locale

Per tenant: base currency, fiscal-year start month, time zone, default units (metric/imperial with conversions), languages. API returns ISO values plus display copy; clients format numbers/dates per locale. Copy is i18n-ready (keys in `copy.py`), right-to-left safe.

### 4. Regional cells

Production runs as **cells**: one full stack (API, workers, Postgres, Redis, Qdrant, object storage) per region. Each tenant is pinned to a home cell chosen at sign-up (data residency). A thin **global control plane** holds only the tenant directory (tenant → cell), auth configuration and billing; it never holds business data.

Rules this imposes on code now, while we run a single cell:

- No query, cache key, queue message, object key or vector point exists without `tenant_id`.
- No cross-tenant joins or aggregates in the cell (platform analytics go through an export pipeline).
- `settings.cell_id` is on every log line, trace and metric.
- Tenant ids are globally unique (UUIDv7), so a tenant can move cells.

## Consequences

- `schema_v0.sql` India tables are generalised in M1/M4/M10 migrations (`export_declarations` → `customs_declarations` with `pack_code` + `data jsonb` validated by the pack's schema; `realisation_certificates` → `realisation_records`; `hs_codes` → `tariff_codes` keyed by schedule).
- Demo tenant "Meridian Exports" (India) remains the primary demo; a second demo tenant importing into the EU or US exercises the other direction.
