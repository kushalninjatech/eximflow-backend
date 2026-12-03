# 0300 · Pack tiers: Basic, Standard or Deep per country, computed from the pack's data

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0127 (pack depth per capability, VERIFY register), 0230 (pack framework v2)
- Implements: GLOBAL_PLAN §2 ("What serving country X means: three depths")
- Screens: SET-11 (country packs), the pack coverage page (Build Map row 211)

## Context

The owner decided on 2026-12-02 that every major trading country is a **Deep** pack. Nothing in
the code said what tier a pack is: `coverage()` (ADR 0127) rates seven capabilities but not the
pack framework v2 facts (tax treatments, e-invoicing, customs value and levies, advance filings,
calendar, residency, document languages, numbering), and there was no overall tier. Country
tickets need one test to prove "this pack is Deep", and the settings screen needs to show the
tier and how much of the pack is still to verify.

Many Deep countries legitimately have no rule of some kind (no FX repatriation rule in HK, SG,
AU or JP; no export incentive; no VAT in HK; no statutory invoice numbering). ADR 0230 says an
empty field means "the pack states nothing yet", never "no such rule", so the absence had to be
representable as a fact.

## Decision

1. **Eleven rows, three depths** (`app/packs/coverage.py`, added next to `coverage()`, which is
   unchanged). `pack_tier(pack, *, has_destination_rule_pack)` returns a `PackTier`: the tier,
   the rows in `TierRow` order (`RowDepth`: row, depth, basis in words, and `missing`: what Deep
   still needs, set exactly when the row is below Deep) and the verification counts.

   | Row | Deep | Standard |
   |---|---|---|
   | `tax_ids` | a tax id with a published or unofficial check digit, or tax ids plus a `NoRule` (the country's id has no check digit) | a tax id (they all have validators) |
   | `registrations` | a pack registration with a validator, or a `NoRule` | a pack registration |
   | `invoice_tax` | an export `TaxTreatment` whose evidence names documents and a deadline, or a `NoRule` (no VAT/GST) | a `TaxTreatment` |
   | `destination` | a starter rule pack for goods entering the country, or an import `AdvanceFiling` | (same) |
   | `export_declaration` | an export declaration with a schema | a named one (with its system) |
   | `import_declaration` | an import declaration with a schema **and** a customs value rule with levies | a named one + a customs value rule |
   | `proceeds` | a realisation scheme with dated periods, or a `NoRule` | a realisation deadline |
   | `incentives` | a tracked programme (rules, windows, sources), or a `NoRule` | programmes by name |
   | `fiscal_year_numbering` | the fiscal-year month + a `NumberingRule`, or a `NoRule` | the fiscal-year month |
   | `retention` | a `RetentionRule` per record type | `record_retention` |
   | `residency` | `residency` set | (same) |

   A pack is **Deep** when every row is Deep, **Standard** when every row is at least Standard,
   else **Basic**. Real data wins over a `NoRule` in the basis; a `NoRule` never stands in for
   the rows every country has (destination, declarations, retention, residency).

   A `NoRule` counts only when the pack holds **no data of the kind it says doesn't exist**: no
   registrations, no tax treatments (of its member state or the union), no realisation scheme,
   no programmes, no numbering rules (`no_rule_contradicts`). Partial data (a realisation
   deadline, programmes listed by name, typed registrations without a validator, treatments
   without evidence) plus "the country has none" is a contradiction, not Deep: the row stays at
   the depth its data earns. On `tax_ids` a `NoRule` means "this id has no check digit" and sits
   beside the tax ids it describes.
2. **`NoRule(PackFact)`** (`app/packs/facts.py`): `code`, `topic` (a `TierRow` value, listed as
   `NO_RULE_TOPICS` in `facts.py` because facts can't import coverage; a test keeps them equal),
   `statement` and the usual provenance, window and member state.
   `CountryPack.no_rules` defaults to empty. `keyed_facts()` yields them **last**, keyed
   `no_rule:<CODE>` (+ member state and window), so no existing key changes and the VERIFY
   register's anchors stay valid; `narrowed_to` keeps the union's and the member state's.
   On the EU pack a member state's `NoRule` counts only for that state. A `NoRule` to verify
   still satisfies its row and counts in `facts_to_verify`.
3. **Verification is separate from tier.** `facts_verified` / `facts_to_verify` count the keyed
   facts by status, plus programmes and claim windows (to verify when `verified=False`) and
   realisation periods and parameters (to verify when they carry `verify` text): exactly the rule
   `scripts/verify_report.py` uses, so the counts can't drift from `VERIFY.md`. A Deep pack with open items is "Deep, to
   verify"; expert sign-off is a later, human step.
4. **Destination rule packs are looked up in the service.** `has_destination_rule_pack(pack)`
   in `country_pack_service.py` reads the shipped starter packs (`app/rules/starter/packs/`): a
   country or region pack (not `_global`) that covers the pack's country (EU member states via
   `EU`, AE via `GCC`) with at least one destination-side or either-side rule. `app/packs` stays
   pure; the answer is passed in.
5. **API.** `GET /country-packs` items gain `tier`, `tier_label` ("Deep", "Standard",
   "Basic"), `facts_verified` and `facts_to_verify`; `GET /country-packs/{code}` also gains
   `tier_rows: [{row, depth, basis, missing}]`. Nothing is renamed or removed.
6. **`tests/packs/deep.py::assert_deep(code)`** computes the tier exactly as the API does and,
   when the pack isn't Deep, fails listing every row below Deep with its `missing` text. Each
   E07 country ticket ends with it.

## Consequences

- Today only IN is Deep; every other pack shows what it still needs, row by row, on the API and
  in `assert_deep`'s message. Raising a tier means adding the data that earns it.
- A country with no such rule adds a `NoRule` with its source instead of leaving a field empty.
  Authors add it as `to_verify` (ADR 0250 decision 9, AUTHORING.md §4); only an expert marks it
  verified. `tests/packs/pack_contents.py` checks its code is unique, its provenance complete,
  its topic one a row reads (not destination, declarations, retention or residency), its
  statement clean, and that no pack data contradicts it ("NoRule contradicts the pack's data").
- Tier labels live in `app/packs/coverage.py` (`TIER_LABELS`) next to the basis wording, because
  this ticket couldn't touch `app/core/copy.py`; they can move there with the coverage copy.
- The seven-capability `coverage()` and its pinned table are unchanged; the coverage page can
  show both.
