# 0284 · Export controls: regimes as pack facts, classifications and licences as records

- Status: accepted
- Date: 2026-12-03
- Implements: GLOBAL_PLAN §5.6 (wave G2, `export-controls`; the plan's "0237"), Build Map BM-116
- Extends: ADR 0230 (pack facts with provenance), 0003 (packs hold jurisdiction), 0006 (RLS, no
  enums), 0074 (archive, not delete)
- Related: 0234/0235 (screening, a separate check), 0231 (invoice legends: the US DCS is a
  `TaxTreatment` of kind `export_control`)

## Context

Exporters of dual-use goods must classify each product against their country's control list
(US Commerce Control List, EU Annex I of Regulation 2021/821, UK Strategic Export Control List,
India's SCOMET, China's dual-use list, Japan's Appended Table 1, Korea's strategic items), hold a
licence where one is needed, draw shipments down against its caps, keep end-user statements with
it, and print the legend the law requires (the US Destination Control Statement). Nothing of this
existed. This decision lays the contract; the API and the checks at order confirmation and
declaration are wave-1 tickets of epic E06, regime data per country is E07.

## Decision

### 1. A regime is a pack fact

`ExportControlRegime` (`app/packs/facts.py`) follows ADR 0230: provenance, effective dates,
optional EU member state. Fields: `code` (UPPER_SNAKE, at most 24 characters: `EAR`,
`EU_DUAL_USE`, `UK_SECL`, `SCOMET`, `CN_DUAL_USE`, `JP_ETCO`, `KR_STRATEGIC`), `name`,
`authority`, `list_name`, `list_version` (at most 120 characters, the width a classification
stores), `code_pattern` (a compiled pattern applied with `re.match` from the start of the code;
it may not accept an empty code), `not_listed_code` (`EAR99`; `None` where the regime has none;
the pattern may not accept it), `general_licences` (names usable as a licence: OGELs, GAET),
`legend_treatment` (code of an `export_control` `TaxTreatment` whose legend controlled shipments
print), `notes`.

`CountryPack.export_control_regimes` defaults to empty ("the pack states nothing yet").
`CountryPack.export_control_regime(code, on)` looks one up; `keyed_facts` keys it
`export_control_regime:<CODE>[:<member state>][:<window>]`, after every other fact so no existing
key moves; `narrowed_to` keeps union-wide and the member state's own rows. A list update is a new
row starting the day after the old one ends, like any dated fact.

`tests/packs/pack_contents.py` checks: one row per code and member state on any day, a pattern
that compiles and accepts neither an empty code nor the not-listed code, a list version that fits,
general licences listed once, a legend treatment that exists in the pack (union-wide or the same
member state) and is of kind `export_control`, and copy that is trimmed and never says "agent" or
"TODO". `GET /country-packs/{code}` returns `export_control_regimes` with the standard fact fields
(`status`, `sources`, `verify`, window, `current`, `member_state`); the pattern is its source text.

This change adds no regime data. The US pack's DCS treatment is coded
`DESTINATION_CONTROL_STATEMENT`; E07's US regime names that code as its `legend_treatment`.

### 2. Which destinations need a licence is a person's decision per shipment

A regime does **not** encode which destinations need a licence. Country charts are
regime-specific and large (the EAR Commerce Country Chart crosses every ECCN's reasons for control
with every destination, then licence exceptions, embargoes and end-use rules; the EU adds national
measures and general authorisations; SCOMET has its own category rules), change often, and a wrong
"no licence needed" is a violation the exporter answers for. Encoding a partial chart would look
authoritative while being incomplete.

Instead, the check ticket asks the person: for a shipment that carries a listed item, a
**licence requirement decision** is recorded per shipment (licence required, with the licence
linked, or not required, with the reason, such as a licence exception), by a named person; items
that are not listed go through a **catch-all questionnaire** (end use, end user, red flags,
military or WMD end use) whose answers are kept with the shipment. A required licence must be
valid on the date, cover the destination and end user, and have enough balance. Deterministic data
(the classification, the licence's caps, countries and validity) is checked by code; the
judgement of whether a licence is required stays with a person and is recorded. A later ticket may
add country-chart data as pack facts to *suggest* the answer, never to replace the decision.

### 3. Tenant records (migration 0355)

Four tenant tables with forced RLS (`tenant_rls_sql`), all deletes of what they point at
restricted:

- `export_control_classifications`: product, `regime` (a pack regime code), `code` or
  `not_listed` (CHECK `not_listed = (code IS NULL)`), `list_version` (from the regime when not
  given), `method` (`self`, `supplier`, `authority`, `advisor`), `classified_by`, evidence
  document, `review_on`, notes; audit, timestamps, archive, version. One **live** classification
  per product and regime (partial unique index); reclassifying archives the old row.
- `export_licences`: the legal entity, regime, authority, number (unique per tenant and regime),
  kind (`individual`, `global`, `general` with its `general_name`), validity, `currency`,
  `value_cap` and `quantity_cap` with `quantity_unit`, `value_used` and `quantity_used` (start at
  0), `countries` (ISO alpha-2 array), `end_users` and `items` (JSON arrays:
  `{"name", "country", "party_id"}`, `{"code", "product_id"}`), the licence document; audit,
  timestamps, archive, version. CHECKs keep amounts with their currency and quantities with their
  unit, caps positive, used amounts not negative, validity ordered, countries well formed.
  Whether used may exceed the cap is the check ticket's rule, not a CHECK, so an overdrawn
  licence recorded from the authority's statement can still be stored and flagged.
- `export_licence_drawdowns`: licence, shipment, optional shipment line, quantity and/or value
  (value with its currency), `created_at`, `created_by`, `reversed_at`. Rows are never edited; a
  mistake is reversed and drawn again, so the history of a licence balance stays auditable. The
  database does not enforce this (the app role has UPDATE and DELETE through `tenant_rls_sql`, as
  on `fx_contract_utilisations`, and no trigger), nor that a drawdown's currency is the licence's:
  the wave-1 drawdown service is the only writer and enforces both.
- `end_user_statements`: optional licence, the party, the signed document (required), signed on,
  valid to; audit, timestamps, archive.

The status values are `StrEnum`s in `app/core/export_control_constants.py`, mirrored by CHECKs.
Schemas (`app/schemas/export_controls.py`): `ClassificationCreate/Read`,
`LicenceCreate/Update/Read`, `DrawdownRead`, `EndUserStatementCreate/Read`. Amounts and quantities
are Decimal strings (floats refused, 4 decimals out), countries known ISO alpha-2 codes listed
once, currencies ISO 4217.

## Consequences

- E07 tickets add regimes to packs with sources; a regime to verify needs a VERIFY register entry
  (ADR 0230 §7) under `pack:<CODE>:export_control_regime:<REGIME>`.
- The wave-1 API validates a classification's regime against the workspace's packs and its code
  against `ExportControlRegime.accepts`, fills `list_version` from the regime in force, and writes
  audit and events; the check ticket builds the licence requirement decision and catch-all
  questionnaire described in §2, drawdowns and the balance.
- The schemas accept 4 decimals on any amount. The wave-1 licence and drawdown services check that
  `value_cap` and a drawdown's `value` fit their currency's minor units
  (`app/services/payments/money.fits_minor_unit`, so a JPY cap of `100.50` is refused) and that
  a drawdown is in the licence's currency.
- EximFlow never applies for a licence or files anything with an authority (hard rule 9).
