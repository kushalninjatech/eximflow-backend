# 0012 · Country-pack framework shape

- Status: accepted
- Date: 2026-12-01
- Implements: ADR 0003 §1

## Decision

1. A pack is an immutable **`CountryPack` dataclass** (`app/packs/base.py`): `code`, `name`,
   `default_currency`, `fiscal_year_start_month`, `tariff: TariffSchedule` (name + allowed
   national digit counts for import and, where different, export), `tax_ids: tuple[TaxIdType]`
   (code, name, validator, holder, `ChecksumStatus`, hint), `declarations` (per
   `TradeDirection`), `incentive_programs`, `customs_systems`, `notes`, `sources`. Code-level
   data only; versioned rule rows (document requirements, check rules, declaration JSON Schemas)
   arrive with the rule-pack engine in M2 and hang off the same `code`.
2. Directory per pack: `app/packs/<iso2 lower-case>/` exporting `PACK`. India is `in_` because
   `in` is a Python keyword. `_global` is the default.
3. **Registry** (`app/packs/registry.py`): `get_pack(code)` never raises. Deep packs by ISO
   alpha-2; the 27 EU member states, `EL` (Greece's VAT prefix) and `XI` (Northern Ireland)
   resolve to the **EU pack specialised by `for_member_state`** (member-state VAT format, EORI
   prefix, currency: CZK/DKK/HUF/PLN/RON/SEK, GBP for XI, EUR otherwise); anything else gets
   `_global`.
4. **Fiscal year** is the usual default for the jurisdiction (statutory where one exists: IN April,
   BD July; otherwise the common practice: JP April, ZA March, calendar year elsewhere). Tenants
   override it; the pack only seeds the default.
5. **Tariff digits** list every length a declaration legitimately uses (CN 10 or 13 with the CIQ
   code, JP 9 or 10 with NACCS, TH 8 or 11 with the statistical suffix). Uncertain counts are
   permissive and marked `TODO(verify)` (AE 8/12, EG 8/10, ZA 8/9).
6. Packs never file anything; declaration types are names for drafted documents (hard rule 9).

## Consequences

Adding a country is one directory plus a registry line; `tests/packs/test_pack_contents.py`
checks every pack for completeness (ISO currency, both trade directions, sources, total
validators, no "agent" in copy).
