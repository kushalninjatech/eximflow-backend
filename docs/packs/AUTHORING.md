# Country-pack authoring guide

The contract for making a country **Deep**. Every E07 country ticket (#8) follows it; later E06
framework tickets append a section in the order listed in section 7 (append-only: never edit another
ticket's section). Where this guide and an ADR differ, the ADR wins (0012, 0018, 0105, 0124, 0127,
0230); tell the orchestrator and fix the guide in a follow-up.

Rules that never bend:

- **Never invent a fact.** An unknown stays empty. Empty means "the pack states nothing yet", never
  "no such rule" (ADR 0230 §1, §6).
- **Hard rule 9:** nothing jurisdiction-specific in the core. The core never branches on a pack code
  or country; behaviour comes from pack data (ADR 0230 §6).
- Packs are pure data plus validators. They import only `app.core` and `app.validators`: no
  database, no vendor SDKs (import-linter enforces it).

## 1. What Deep means

A pack is **Deep** when the country, as the tenant's home country, passes the **13-step AI-off
acceptance test** (`docs/product/CORE_PRODUCT_CHECKLIST.md` §6; the test itself is
`docs/plans/C-acceptance.md` and `tests/integration/e2e/test_core_v1_acceptance.py`). That
includes the export declaration, the invoice tax treatment, proceeds and refunds. The depth
definitions are `docs/product/GLOBAL_PLAN.md` §2 (what Basic, Standard and Deep mean per capability);
the cross-cutting facts a pack states are §5 (framework v2 in §5.1).

Owner decision, 2 Dec 2026: every major trading country is Deep from day one (HK, AE, EU-27, US,
CA, MX, GB, CH, TR, SA, CN, JP, KR, TW, SG, TH, VN, MY, ID, PH, BD, LK, AU, BR, ZA; IN completed).

Per capability, Deep means (GLOBAL_PLAN §2): tax ids validated with the published check digit;
registrations typed, validated and read by rules; invoice tax treatment with the checks that block
finalising; a full export declaration schema; an import declaration with duty and tax computed;
a realisation scheme for proceeds; programme rules with dated rates for refunds and incentives;
statutory fiscal year and numbering; record retention per record type; a residency position; and
every fact marked to verify with its official source (expert sign-off later turns it verified). Where the country genuinely has
no such rule (no FX repatriation rule, no export incentive), the pack says so as a fact to verify
rather than leaving the field empty; the framework for that ("pack tiers", ticket #21, ADR 0300)
is built in parallel: this guide describes it in section 6 as that ticket states it.

## 2. Pack layout

One directory per country under `app/packs/<iso2>/`, lower-case ISO 3166-1 alpha-2. A directory
whose name is a Python keyword or builtin takes a trailing underscore (`in_`, because `in` is a
keyword; `id` is imported as `id_` in the registry). Files, as in the two deepest packs
(`app/packs/in_/`, `app/packs/eu/`):

| File | Holds | In `in_/` | In `eu/` |
|---|---|---|---|
| `__init__.py` | exports `PACK` only | yes | yes (also `for_member_state`) |
| `pack.py` | the one `CountryPack(...)` and the small fields written inline | `app/packs/in_/pack.py` | `app/packs/eu/pack.py` |
| `facts.py` | the nine ADR 0230 facts as `Final` tuples (`TAX_TREATMENTS`, `E_INVOICE`, `RETENTION`, `CUSTOMS_VALUE_RULES`, `ADVANCE_FILINGS`, `CALENDAR`, `RESIDENCY`, `NUMBERING`; a `DOCUMENT_LANGUAGES` tuple when a pack first states one) | yes | yes |
| `tax_ids.py` | tax-id validators (`validate_gstin`) built with `check_tax_id` | yes | `vat.py` (`validate_vat`, `validate_eori`, member-state table) |
| `registrations.py` | `REGISTRATIONS`: licences, bank codes, authorisations (ADR 0078) | yes | none |
| `customs.py` | `DeclarationSchema` per declaration type (ADR 0098) | yes | none yet |
| `documents.py` | `DOCUMENT_DECLARATIONS`: wording documents must print (ADR 0124) | yes | none |
| `programmes.py` | `PROGRAMMES`: incentive and refund programmes with blocker rules (ADR 0045) | yes | `relief.py` |
| `payments.py` | the `REALISATION` scheme (stages, periods, certificate format) | yes | none |
| `remittance.py` | `REMITTANCE` scheme and `PARAMETERS` (ADR 0104, 0105) | yes | `relief.py` holds `PARAMETERS` |
| `tariff.py` | `TariffData`: dated rates and export policy per tariff line (ADR 0084) | yes | none |

Create only the files the country has data for; do not create empty ones. Shared building blocks
live one level up and are read-only for a country ticket: `app/packs/base.py` (types and
`check_tax_id`), `app/packs/facts.py` (fact types and `verified()` / `to_verify()`),
`app/packs/incentives.py` (reusable blocker rules such as `declaration_required`, `flag_required`),
`app/packs/customs.py` (`DeclarationSchema`, generic schemas), `app/packs/tariff.py`,
`app/packs/document_wording.py` (resolves which declarations a document prints).

**The registry line.** `app/packs/registry.py` builds `PACKS` from a tuple of packs. A new pack
adds its import and one line in that tuple, as in `in_.PACK,` / `eu.PACK,`:

```python
from app.packs import _global, ae, bd, ca, cn, eg, eu, in_, jp, ke, kr, ma, mx, ng, th, us, vn, za
...
        for p in (
            _global.PACK,
            in_.PACK,
            ae.PACK,
            eu.PACK,
```

(`app/packs/registry.py`.) `get_pack(code)` never raises: a country without a pack gets `_global`.
Add the pack's import in the same import line (keep it sorted, as `ruff` formats it) and its
line in the tuple.

**A tariff with line data** is registered separately, one line per pack, in
`app/packs/tariff_registry.py` (`TARIFF_DATA`, currently IN and CN).

**EU member states.** The EU pack (`code="EU"`) serves all 27 members plus `XI` (Northern Ireland).
A fact that applies to one state sets `member_state="DE"` (ISO alpha-2); a fact without it is
union-wide. `CountryPack.narrowed_to(code)` keeps the union-wide rows and that state's own, and
`eu.for_member_state` uses it, then sets the state's currency, VAT and EORI validators and the
calendar's holiday country (`XI` resolves to `GB`, subdivision `GB-NIR`). `member_state` is
valid only in the EU pack (the contents test fails otherwise). Example,
`app/packs/eu/facts.py`:

```python
    RetentionRule(
        code="BOOKS_AND_CUSTOMS_DOCUMENTS",
        member_state="DE",
        name="Books, annual statements and customs documents",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
```

`CountryPack.member_state` itself (the pack-level field) is set only by `for_member_state`
(`app/packs/eu/pack.py`: `member_state=code`); a country author never sets it by hand.

## 3. Field-by-field table

Every field of `CountryPack` (`app/packs/base.py`, 28 fields), in declaration order. Check it
against the code with:

```
uv run python -c "import dataclasses; from app.packs.base import CountryPack; print([f.name for f in dataclasses.fields(CountryPack)])"
```

"Required" means the dataclass has no default: the pack does not build without it. For a Deep pack
fill every row whose country has the thing, and say so as a `NoRule`-style fact to verify (section 6)
where the country has none.

| Field | Type | What fills it | Example | Read by |
|---|---|---|---|---|
| `code` | `str`, required | ISO alpha-2 in upper case (`"IN"`), `"EU"` or `"_global"`; the registry key | `app/packs/in_/pack.py`: `code="IN"` | `app/packs/registry.py` (`PACKS`, `get_pack`) |
| `name` | `str`, required | English country name | `app/packs/in_/pack.py`: `name="India"` | `app/services/country_pack_service.py` (summary and detail) |
| `default_currency` | `str`, required | ISO 4217 code of the home currency | `app/packs/in_/pack.py`: `default_currency="INR"` | `app/services/customs_declaration_service.py` (`_base_currency`, the declaration's base currency) |
| `fiscal_year_start_month` | `int`, required, 1-12 (checked in `__post_init__`) | The usual statutory or common default; tenants may override | `app/packs/in_/pack.py`: `fiscal_year_start_month=4` (Companies Act 2013 s.2(41), cited in `notes`) | `app/services/clerk_sync_service.py` and `app/services/dev_workspace_service.py` (new workspace default), `app/services/country_pack_service.py` |
| `tariff` | `TariffSchedule`, required | Schedule name and the national digit counts per direction: `TariffSchedule(name, import_digits, export_name, export_digits, national_chapters)`; line-level rates and export policy are separate `TariffData` in `tariff.py`, registered in `tariff_registry.py` | `app/packs/in_/pack.py`: `TariffSchedule(name="ITC-HS", import_digits=(8,), export_digits=(8,))`; EU: `TariffSchedule(name="TARIC", import_digits=(10,), export_name="Combined Nomenclature", export_digits=(8,))` in `app/packs/eu/pack.py` | `validate_tariff_code` (`app/seed/reference.py`), `app/services/product_catalog_service.py`, `app/packs/coverage.py`, `app/packs/tariff_registry.py` |
| `tax_ids` | `tuple[TaxIdType, ...]` | One `TaxIdType(code, name, validator, holder, checksum, hint)` per national tax identifier; `checksum` is `VERIFIED` only for a published algorithm, `UNOFFICIAL` for a widely used unpublished one, else `NONE`; the validator comes from `check_tax_id` in `tax_ids.py`, validated in `tax_id_check.py` | `app/packs/in_/pack.py`: `TaxIdType("GSTIN", "GST identification number", validate_gstin, TaxIdHolder.BUSINESS, ChecksumStatus.VERIFIED, ...)`; validator in `app/packs/in_/tax_ids.py` | `app/packs/tax_id_check.py` (`assess_tax_ids`) via `app/services/party_service.py`; `registration_types()`; `app/packs/coverage.py` |
| `declarations` | `tuple[DeclarationType, ...]` | One per customs declaration the country uses, per direction: `DeclarationType(code, name, direction, system, schema)`; `schema` is a `DeclarationSchema` from `customs.py` (fields, shapes, cross-field rules, event kinds; ADR 0098); `None` falls back to the generic schema | `app/packs/in_/pack.py`: `DeclarationType("SHIPPING_BILL", "Shipping bill", EXPORT, "ICEGATE", SHIPPING_BILL)`; the schema is `SHIPPING_BILL` in `app/packs/in_/customs.py` | `app/services/customs_declaration_service.py` (`types`), `app/packs/customs.py` (`schema_for`, `declaration_type`), `app/packs/coverage.py` |
| `incentive_programs` | `tuple[IncentiveProgram, ...]` | Refund, incentive and relief programmes (`incentives.py` blocker rules, claim windows, steps, records, sources); programme rules live in `programmes.py` | `app/packs/in_/programmes.py`: `RODTEP = IncentiveProgram("RODTEP", ..., rules=RODTEP_RULES, kind=ProgrammeKind.INCENTIVE, sources=(...))`, wired as `incentive_programs=PROGRAMMES` in `app/packs/in_/pack.py`; EU lists names with `kind=RELIEF` in `app/packs/eu/pack.py` | `app/services/cost_sheet_service.py`, `app/services/report_service.py`, `app/services/country_pack_service.py`, `app/packs/coverage.py` |
| `customs_systems` | `tuple[str, ...]` | Names of the national customs and single-window systems | `app/packs/in_/pack.py`: `("ICEGATE", "SWIFT (Single Window Interface for Facilitating Trade)")` | `app/services/country_pack_service.py` (detail) |
| `notes` | `tuple[str, ...]` | Short, plain-English notes people should know; never a place to state a rule the core must read | `app/packs/in_/pack.py`: `"Realisation of export proceeds is evidenced by e-BRC / FIRA."` | `app/services/country_pack_service.py` (detail) |
| `sources` | `tuple[str, ...]` | https URLs the pack's own data was built from (distinct from each fact's `provenance`) | `app/packs/in_/pack.py`: `"https://www.dgft.gov.in/CP/?opt=iec-profile-management"` | `app/services/country_pack_service.py` (detail) |
| `member_state` | `str \| None` | **Never set by a country author.** `for_member_state` sets it on the specialised EU pack | `app/packs/eu/pack.py`: `member_state=code` inside `for_member_state` | `CountryPack.country` and `keyed_facts()` keys; `app/services/pack_facts.py` |
| `realisation` | `RealisationScheme \| None` | The proceeds scheme: stages, bank evidence, dated periods, certificate format and import, filing draft (ADR 0045, 0104, 0105); `None` when the jurisdiction has none | `app/packs/in_/payments.py`: `RealisationScheme(name="Export realisation (FIRA, e-BRC)", stages=(...), deadline_months=9, periods=PERIODS, certificate=EBRC_FORMAT, ...)`, wired as `realisation=REALISATION` | `app/services/report_service.py`, `app/services/shipments/coordinator.py`, `app/services/payment_service.py` (via `RealisationService`), `app/packs/coverage.py` |
| `record_retention` | `RecordRetention \| None` | The statutory rule a **workspace deletion** applies today (ADR 0068): years, document types to keep, basis, sources; `None` falls back to `_global`'s | `app/packs/in_/pack.py`: `RecordRetention(years=8, document_types=TRADE_RECORD_TYPES, basis="Invoices, shipping bills, ...", sources=(...))` | `app/packs/registry.py` (`record_retention`) via `app/services/data_rights_service.py`; `app/packs/coverage.py` |
| `registrations` | `tuple[RegistrationType, ...]` | Registrations beyond the tax ids: export licences, bank codes, certifications (ADR 0078): `RegistrationType(code, name, validator, hint, expires, on_trade_documents, multiple)`. A tax id becomes a registration type automatically (`registration_types()`); do not repeat it | `app/packs/in_/registrations.py`: `RegistrationType("AD_CODE", "AD code (authorised dealer bank code)", validate_ad_code, hint=..., multiple=True)` | `app/services/company_service.py`, `app/services/registration_timers.py`, `app/services/country_pack_service.py`; rules read them by code (`DeclarationFacts.registrations`) |
| `remittance` | `RemittanceScheme \| None` | Inward remittance message people map to invoices (ADR 0104): reference, bank and branch code patterns, purpose codes | `app/packs/in_/remittance.py`: `RemittanceScheme(name="Inward remittance message (IRM)", short_name="IRM", reference_label="IRM number", ...)` | `app/services/remittance_service.py` (a pack without one has no remittances), `app/services/country_pack_service.py` |
| `parameters` | `tuple[PackParameter, ...]` | Effective-dated values shown on SET-11 (ADR 0105): `PackParameter(key, label, value, sources, unit, effective_from, effective_to, applies_to, verify)` | `app/packs/in_/remittance.py`: `PackParameter(key="ebrc_goods_purpose_codes", ..., effective_from=date(2024, 3, 26), applies_to="IRMs for exports of goods")` | `app/services/country_pack_service.py` (SET-11) |
| `tax_treatments` | `tuple[TaxTreatment, ...]` | Invoice treatments with legend and evidence rule: code, kind, effect, destinations, legend (+ `legend_required`, `legend_verbatim`), required registrations, buyer ids, e-invoice scheme, evidence (documents, deadline, consequence) | `app/packs/in_/facts.py`: `EXPORT_LUT` and `EXPORT_IGST_PAID` in `TAX_TREATMENTS`; EU: `TAX_TREATMENTS` in `app/packs/eu/facts.py` (intra-Community and export) | invoice-tax (#53, #60, #66, #69); `app/services/pack_facts.py` (API) |
| `e_invoice` | `tuple[EInvoiceScheme, ...]` | Scheme code and name, who issues it, supplies in scope, reference label and pattern, phases (start date, scope, threshold, currency), issue deadline, placeholder ids | `app/packs/in_/facts.py`: `EInvoiceScheme(code="IRN", name="GST e-invoice (IRN)", issued_through="Invoice Registration Portal (IRP)", ...)`; EU: `VIDA_DRR` in `app/packs/eu/facts.py` | invoice-tax (#53, #57, #60, #66) |
| `retention` | `tuple[RetentionRule, ...]` | Per record class: years, start event, legal basis, the product's document types, direction | `app/packs/in_/facts.py`: `RetentionRule(code="GST_RECORDS", years=6, start=StartEvent.ANNUAL_RETURN_DUE, document_types=("CI", "FREIGHT_INV", "PAYMENT_ADVICE"), ...)`; EU DE row `BOOKS_AND_CUSTOMS_DOCUMENTS` in `app/packs/eu/facts.py` | retention-residency (#73); the longest row covering a document type wins |
| `customs_value` | `tuple[CustomsValueRule, ...]` | Value basis (CIF, CFR, FOB), description, legal basis, ordered `ImportLevy` rows (base = `CUSTOMS_VALUE` and earlier levies) | `app/packs/in_/facts.py`: `CustomsValueRule(basis=ValueBasis.CIF, ..., levies=(ImportLevy(code="BCD", name="Basic customs duty", base=(CUSTOMS_VALUE,), ...), ...))` | import side (#78, #93, #103) |
| `advance_filings` | `tuple[AdvanceFiling, ...]` | Code, name, direction, who files, system, goods in scope, deadlines per mode and variant (hours before an event, or the end of a day relative to it) | `app/packs/eu/facts.py`: `AdvanceFiling(code="ENS", ..., deadlines=(FilingDeadline(mode=TransportMode.SEA, variant="container", event=DeadlineEvent.LOADING, hours_before=24, ...), ...))`; IN `ADVANCE_FILINGS` in `app/packs/in_/facts.py` | import side (#78, #88), calendars (#26) |
| `calendar` | `tuple[PackCalendar, ...]` | Weekend days, holiday source, ISO country and ISO 3166-2 subdivision of the holidays. No holiday dates, no business-day arithmetic | `app/packs/in_/facts.py`: `PackCalendar(weekend=(Weekday.SAT, Weekday.SUN), holiday_source=HolidaySource.PYTHON_HOLIDAYS, holiday_country="IN", ...)` | calendars (#26, #35) |
| `residency` | `Residency \| None` | Suggested cells (`KNOWN_CELLS` in `app/packs/facts.py`) and `ResidencyRule`s: records-in-country, how to get authorisation, duties the tenant owes | `app/packs/in_/facts.py`: `Residency(suggested_cells=("in-1",), rules=(ResidencyRule(code="DPDP_LOCALISATION", ...), ...))` | retention-residency (#73, #74) |
| `document_languages` | `tuple[DocumentLanguageRule, ...]` | Document (type code or `RECORDS`), required ISO 639 languages, conclusive language, whether translations are allowed. Neither IN nor EU states one yet; the shape is `DocumentLanguageRule(document=, languages=, rule=, conclusive=, translations_allowed=)` in `app/packs/facts.py` | no IN or EU row exists; the type is in `app/packs/facts.py` (`class DocumentLanguageRule`) | doc-languages (#141, #142) |
| `numbering` | `tuple[NumberingRule, ...]` | Document, rule in words, pattern and/or maximum length, example | `app/packs/in_/facts.py`: `NumberingRule(document="CI", rule="A consecutive serial number of at most 16 characters", max_length=16, ...)` | invoice-tax (#53) |
| `document_declarations` | `tuple[DocumentDeclaration, ...]` | Wording a document must print (ADR 0124): `code`, `document_types`, `text` with `{TYPE}` registration placeholders, `directions`, `when`, `label`, `replaces`, `sources`, `verify`. `_global`'s print everywhere unless a country declaration `replaces` them. Code is lower_snake with dots (`in.ci.export_under_lut`) | `app/packs/in_/documents.py`: `DocumentDeclaration(code="in.ci.export_under_lut", document_types=frozenset({"CI"}), text="SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING ... (LUT ARN {LUT})", ...)` | `app/packs/document_wording.py` (`declarations_for`), the compose document engine |
| `accounting` | `AccountingProfile \| None` | The name of the indirect tax in the books (ADR 0117); `None` means "Tax" | `app/packs/in_/pack.py`: `AccountingProfile(tax_label="GST")` | `app/services/tally/engine.py` |

Notes on the table:

- **`record_retention` and `retention` are two fields.** `record_retention` (ADR 0068) is what a
  workspace deletion applies today and what the coverage page describes; `retention` (ADR 0230)
  is the per-record-class facts with provenance. Fill both until retention-residency (#73) derives
  one from the other; keep them consistent (IN: 8 years in `record_retention`, per-class rows in
  `retention`).
- **`tax_ids` vs `registrations`.** A tax id is also a registration (`registration_types()` adds it,
  and does not repeat a code the pack already lists). Put the number the tax authority issues on
  every business in `tax_ids`; put licences, bank codes and authorisations in `registrations`.
  A registration a tax treatment requires (`required_registrations=("LUT",)`) must exist in the
  pack; a buyer id it names (`buyer_ids`) must be in `tax_ids` (the contents test checks both).
- **Where a pack has data, `TaxTreatment`, `RetentionRule` and the others reference document type
  codes** from the `document_types` registry (`KNOWN_DOCUMENT_TYPES` in
  `tests/packs/pack_contents.py`). ADR 0230 §4 gives the mapping (invoices to `CI`, customs
  declarations to `CUSTOMS_DEC`, accounting vouchers to `CI`, `FREIGHT_INV`, `PAYMENT_ADVICE`, transport documents
  to `BL`, `SWB`, `AWB`, `CMR`).
- `CountryPack.__post_init__` rejects a fiscal year start outside 1-12; each fact validates itself
  when built (`app/packs/facts.py`), so a bad row fails at import.

## 4. Provenance rules and the verify register

Every fact (every row in the nine v2 fields, plus nested evidence rules and import levies)
carries a `Provenance(sources, status, verify)` (ADR 0230 §2). Build it with `verified(...)` or
`to_verify(..., what=...)` from `app/packs/facts.py`.

**The three rules.**

1. **`verified` is reserved for expert sign-off.** Pack authors and agents never mark a fact
   `verified` (TICKET_STANDARD §10; owner decision, epics #8 and #298). Only an expert's sign-off,
   done by the orchestrator and not in a pack ticket, turns a fact into `verified(...)`: it then
   cites an `https://` primary source and has an empty `verify`. The existing verified facts in IN
   and EU show what a signed-off fact looks like, for example `app/packs/in_/facts.py`:
   `provenance=verified(RULE_46)`. Do not copy that form into a new fact.
2. **Every fact you add is `to_verify(..., what=...)`**, with the official source URL and its
   access date in `sources`, a verify note and a register entry. Even a fact read on a primary
   source is `to_verify` until sign-off. `what=` says exactly what to check, and the fact has an entry (or
   a `data:` anchor on an existing entry) in `docs/reference/verify_register.yaml` (ADR 0127).
   Example, `app/packs/in_/facts.py`: `to_verify("CGST Rules r.96A(1)(a)", "docs/product/GLOBAL_PLAN.md §5.4", what="GLOBAL_PLAN §5.4 marks the Rule 96A wording unverified: confirm the period, ...")`,
   anchored in the register as `- {data: "pack:IN:tax_treatment:EXPORT_LUT:evidence"}`.
3. **Never invent.** A fact you cannot source stays out of the pack. Do not guess a period, a rate
   or a wording to fill a field; leave it empty (it shows as "the pack states nothing yet").
   Legends the law gives verbatim are copied verbatim (`legend_verbatim=True`); where the law only
   asks for a reference, the legend is EximFlow's wording and `legend_verbatim` is false (ADR 0230
   §2). A `to_verify` rule still applies, and the API shows it as "Rule to verify". A blocking rule
   in a Deep pack needs expert sign-off (GLOBAL_PLAN §2).

Standard packs (ADR 0230 §2) load only facts that were read on an official source; Deep packs
also load the research's unverified ones. Either way an author writes them as `to_verify`. Research notes live in `docs/product/research/global/`
(`UNVERIFIED.md` lists the 290 unverified rows).

Pack data that is not a `PackFact` (programmes, windows, realisation periods, `PackParameter`)
carries its own `sources` and optional `verify` text, and verify-note comments in code (the
TODO-verify marker) also need a register entry. Never leave one on a rule that blocks.

**Register workflow.**

1. Add the fact as `to_verify(..., what=...)`.
2. Add an entry to `docs/reference/verify_register.yaml` (or a `data:` anchor on an existing one).
   The key is the fact's stable key from `CountryPack.keyed_facts()`:
   `pack:IN:retention:CUSTOMS_RECORDS`, `pack:EU:retention:BUSINESS_RECORDS:NL`,
   `pack:IN:tax_treatment:EXPORT_LUT:evidence`.
3. Regenerate the report and check it:

```
make verify-report          # regenerates docs/reference/VERIFY.md
make verify-report-check    # fails if a note or datum has no entry, or VERIFY.md is stale
uv run pytest tests/scripts/test_verify_report.py
```

`tests/scripts/test_verify_report.py` names the missing key (every TODO-verify marker and every
unverified pack datum has an entry; no entry points at something gone; `VERIFY.md` is what the
register generates). When you settle an item, remove the note in code and then the entry.

## 5. Tests a pack must pass

- **`tests/packs/pack_contents.py`: `problems(pack)`** returns every rule a pack's facts break as
  readable lines; it is data-driven, so a new pack is checked without touching it. It checks that:
  every fact has a source and a status; a verified fact cites an `https://` URL; a fact to verify
  says what to check; codes are UPPER_SNAKE and unique and rows sharing a key do not overlap in
  time; a treatment that requires a legend has one; registrations, buyer ids and e-invoice schemes
  that a treatment names exist in the pack; document type codes are known (`KNOWN_DOCUMENT_TYPES`;
  an integration test checks them against the database); currencies are ISO 4217; residency cells
  are in `KNOWN_CELLS`; `member_state` appears only in the EU pack; the calendar's holiday country is the
  pack's own; copy never says "agent" or "TODO".
- **`tests/packs/test_pack_facts.py`** runs `problems()` over every registered pack and several
  member-state specialisations (`ALL = [*list_packs(), *SPECIALISED]`). Your pack must appear in
  the registry to be covered. Run it: `uv run pytest tests/packs`.
- **The pack's own unit tests**, `tests/packs/test_<iso2>.py` (as `tests/packs/test_in.py`,
  `tests/packs/test_eu.py`): every validator with synthetic ids built in `tests/packs/synth.py` (no
  real customer data anywhere), each failing check, each declaration schema, each rule. Also see
  `tests/packs/test_tax_ids.py`, `tests/packs/test_registrations.py`,
  `tests/packs/test_customs_schemas.py`, `tests/packs/test_document_wording.py`,
  `tests/packs/test_coverage.py` (its `EXPECTED` table is not edited by country tickets).
- **`GET /country-packs/{code}`** (SET-11, `app/api/v1/endpoints/country_packs.py`) returns the
  pack's parameters, schemes, programmes and the nine facts with `status`, `sources`, `verify`,
  window, `current` and `member_state`; EU states return the union's rows plus their own; unknown
  codes are a 404 problem. Tests: `tests/api/test_country_packs_endpoints.py` and
  `tests/integration/payments/test_country_packs_api.py`. A country ticket proves its pack through
  this endpoint for its code.
- **The acceptance case file** (section 7, #155) is a separate wave-2 ticket: the country's 13-step
  scenario is not part of a pack ticket.

## 6. Coverage

`app/packs/coverage.py` (ADR 0127) scores depth from the pack's own data, so it cannot drift from
what the code does. `coverage(pack, tariff)` returns one `CapabilityDepth(capability, depth,
basis)` per `Capability`, in order: `TAX_IDS`, `TARIFF`, `CUSTOMS`, `INCENTIVES`, `REALISATION`,
`REGISTRATIONS`, `RECORD_RETENTION`. `Depth` is `deep`, `standard`, `basic` or `none`. What puts a
capability at Deep today:

| Capability | Deep when |
|---|---|
| tax ids | a `TaxIdType` has `ChecksumStatus.VERIFIED` (published check digit) |
| tariff | `TariffData` registered in `tariff_registry.py` with dated rates or export policy |
| customs | a `DeclarationType` has a `schema` |
| incentives | a programme is "tracked": a money kind, blocker rules, claim windows and sources |
| realisation | a `RealisationScheme` with `periods` and a certificate format or a `remittance` scheme |
| registrations | at most Standard (`pack.registrations` non-empty) |
| record retention | at most Standard (a country `record_retention` that is not `_global`'s) |

**The target for Deep** is every capability at its highest depth the country can honestly reach,
plus the framework v2 facts of section 3, plus the 13-step test passing. The tier computation
that turns these into one Basic, Standard or Deep verdict per pack is ticket #21 (ADR 0300): as
the ticket states it, it adds `pack_tier(pack, has_destination_rule_pack=...)` returning a `Tier`
and eleven rows (tax ids, registrations, invoice tax, destination, export declaration, import
declaration, proceeds, incentives, fiscal year and numbering, retention, residency), a `NoRule` fact
so "the country has no such rule" is representable (as a fact to verify), `facts_verified` and
`facts_to_verify` counts, and a test helper `assert_deep(code)` in `tests/packs/deep.py` that fails
listing every row's `missing` text. Until #21 merges those names do not exist on `dev`; once it
has, an E07 ticket's last step is `assert_deep("<ISO2>")`, and this section is the place its
author updates the table above. Verification state is separate from tier: a Deep pack with open
`to_verify` items is "Deep, to verify"; expert sign-off is a later, human step (G5).

## 7. Sections added later

Each section below is written by the named framework ticket, appended in this order. Until then it
is a placeholder; an E07 ticket must not depend on its contents.

### Calendars and deadlines

A pack declares only a `PackCalendar` fact: `weekend` (a tuple of `Weekday`), `holiday_source`
(`python-holidays`), `holiday_country` and `holiday_subdivision`. Never put holiday dates or
arithmetic in a pack. `holiday_country=None` means the country asked for (the EU union row; the
member-state pack sets its own, and `GB-NIR` for XI). `holiday_subdivision` is an ISO 3166-2 code
such as `GB-NIR`; it must exist in the `holidays` package, or the calendar reports
`holidays_known=False` and the inventory test fails. Check a new row with
`calendar_for("XX", date.today()).holidays_known`.

The core reads the row through `get_pack(code).calendar_on(day)` (ADR 0280). A country with no
row in force gets Saturday-Sunday, no holidays and `calendar_known=False`, so the UI can say
"calendar not confirmed"; it is never read as "no rule".

`Deadline` is evaluated by `due_date`: `days` or `months` after the start day, counted as
calendar days, working days (this calendar's weekend and holidays) or months (day clamped to the
month end), then `end_of_month` moves the result to the last day of that month. Calendar-day and
month results are not rolled to a working day. `FilingDeadline` is evaluated by `filing_due`:
`hours_before` elapsed hours before the event, or `end_of_day_offset` (0 to -30) days before it at
23:59:59 in the port's time zone. Datetimes must be timezone-aware.

#35 (holiday overrides) and #31 (port time zones) add to this section.

### Invoice tax treatments and e-invoice references

To be written by #53 (contract); #57, #60, #66 and #69 add to it.

### Retention and residency

Retention written by #73 (ADR 0282); #74 adds residency notes.

What the core does with a pack's `retention` rows when a workspace is deleted:

- **The longest applicable row keeps the document.** A row applies to a document when its
  `document_types` list the document's type, it is in force on the document's date, and its
  `direction` is empty or the document's (shipment's or order's) direction; unknown direction
  means both. The row whose period ends latest wins, so list every row the law has: a shorter row
  never cuts a longer one short. An empty `document_types` means records the product doesn't hold
  as documents (books): the row is shown but keeps no document.
- **Which packs.** The legal entity's pack, and for customs records (document category `customs`)
  also the packs of the shipment's declaration countries. An EU member state gets the union rows
  plus its own (`member_state`); give a state's row its own code or the same code with
  `member_state` set.
- **The start event decides the date.** `ISSUE`, `INVOICE_DATE`, `END_OF_CALENDAR_YEAR`,
  `END_OF_FISCAL_YEAR` (the entity's fiscal year) are exact; `EXPORT`, `IMPORT_ENTRY`,
  `CUSTOMS_CLEARANCE` and `DECLARATION_ACCEPTANCE` are exact when the shipment's declaration (or BL)
  holds the date. Any other start is **assumed**, and the document says so: time of supply and
  earlier of invoice or payment at the end of the record's fiscal year; annual return due, filing
  deadline, end of tax year, end of the transaction, claim payment, and a customs event whose date
  isn't held one year after it (they come after the close); a later trade date held wins. Choose the start the statute
  states; if it counts from something `StartEvent` lacks, take the nearest one that is never
  earlier and say so in `notes`.
- **No row: the default.** 10 years from the end of the calendar year, basis `default`. The
  documents kept are `TRADE_RECORD_TYPES`, the types of `record_retention` and the types of any
  row; every other document is deleted with the workspace (ADR 0282 §1), so list a type in a row
  to keep it. `record_retention` itself is only the sentence on the deletion screen.
- **Codes are contracts.** The basis `<pack>:<code>[:<member state>]` is stored on each retained
  document (≤ 120 characters); renaming a row's code leaves old decisions with the old name.

### Import side (customs value, levies, advance filings)

Written by #78 (contracts, ADR 0283); #88, #93 and #103 add to it.

What the core does with a pack's import facts, so authors know what each one drives:

- **`customs_value` levies become duty lines.** For each line of an import declaration the core
  writes one `customs_duty_lines` row per `ImportLevy`, in the order the pack lists them
  (`position` 1, 2, 3 …), with `base_amount` = the sum of the levy's `base` components
  (`CUSTOMS_VALUE` and earlier levy codes), `rate` = `ImportLevy.rate` (a **percentage**:
  `Decimal("10")` is 10 %, stored as `10.0000`) and `recoverable` copied from the levy. The rows
  are in the declaration's base currency (the pack's currency). A levy with `rate=None` takes the
  tariff line's rate or one a person enters (`source = "entered"`); state a rate only when it is
  the same for every tariff line. Say `recoverable=True` only when the levy is creditable as input
  tax; leave it `None` when the sources don't say (the core then counts it as a cost).
- **`advance_filings` become deadline-tracked records.** For an import shipment the core creates one
  `advance_filings` record per `AdvanceFiling` of the destination pack whose deadline row matches
  the shipment's mode (and variant), copying `code`, `name`, `mode`, `variant`, `event` and the
  deadline `rule` (as `due_rule`), plus the fact's provenance (`fact_status`, `fact_verify`). The
  `filed_by` parties are offered as the filer. EximFlow never files anything (hard rule 9): the
  record tracks what the named filer reports.
- **Provenance travels with the data.** A duty line or filing made from a `to_verify` fact carries
  `fact_status = "to_verify"` and is shown as such; verifying the fact in the pack doesn't rewrite
  records already made.
- **Codes are contracts.** `ImportLevy.code` (≤ 32 characters) and `AdvanceFiling.code`
  (≤ 48 characters) are stored on records; renaming one in a pack orphans the records that used it.
  Add a new code instead and end the old one with `effective_to`.
- A pack with no import facts still works: people enter duty lines and add filings by hand.

### Export-control regimes

Written by #109 (contracts, ADR 0284); #115 and #116 add to it.

`CountryPack.export_control_regimes` is a tuple of `ExportControlRegime` facts
(`app/packs/facts.py`), one per control list the country's licensing authority keeps. It is not
one of ADR 0230's nine fields but follows the same rules: provenance on every row, effective
dates, `member_state` only in the EU pack.

| Field | What to put | Example (US EAR) |
|---|---|---|
| `code` | UPPER_SNAKE, at most 24 characters; what classifications and licences store | `"EAR"` |
| `name`, `authority` | The regime's and the licensing authority's names | `"Export Administration Regulations"`, `"BIS"` |
| `list_name`, `list_version` | The control list and the version in force (at most 120 characters) | `"Commerce Control List"`, `"15 CFR 774 Supp. 1 (2026)"` |
| `code_pattern` | `re.compile(...)` of a listed code's shape; applied with `re.match`, so end it with `$` to forbid trailing text; must not accept an empty code | `re.compile(r"^[0-9][A-E][0-9]{3}[a-z0-9.]*$")` |
| `not_listed_code` | The regime's own "not on the list" code, which the pattern must not accept; `None` where there is none | `"EAR99"` |
| `general_licences` | Names of open or general licences usable as a licence | UK: OGEL names; IN: `"GAET"` |
| `legend_treatment` | Code of the pack's `TaxTreatment` of kind `export_control` whose legend controlled shipments print | `"DESTINATION_CONTROL_STATEMENT"` (US) |
| `notes` | Plain-English notes for people | |

Rules (`tests/packs/pack_contents.py`, `export_control_problems`): a code is listed once per
member state on any day (a new list version is a new row starting the day after the old one
ends); the pattern compiles and accepts neither an empty code nor the not-listed code; the legend
treatment exists and is an export-control treatment.

Do **not** encode which destinations need a licence (country charts, licence exceptions): the
product asks a person per shipment, with a catch-all questionnaire for items that are not listed
(ADR 0284 §2). A regime to verify needs a VERIFY register entry keyed
`pack:<CODE>:export_control_regime:<REGIME>`.

### Destination requirements

Written by #128 (ADR 0285); data in #132 and #133. Destination requirements are rules in a rule
pack (`app/rules/starter/packs/*.yaml` or a workspace pack), not country-pack facts. Besides
documents, a rule can ask for:

| `requirement_kind` | Needs | Row code | Received when |
|---|---|---|---|
| `reference` | `reference_label`, optional `reference_pattern` (full match, no repeated group that itself repeats) | `REF_<LABEL>` | a person records a value that matches |
| `registration` | `registration_type` (a code) | `REG_<TYPE>` | the provider holds a live registration of that type (our company registrations; a party's KYC file by kind or title) |
| `statement` | `statement_text`, `statement_documents` (CI, PL ...) | `STMT_<RULE_KEY>` | always (it prints on those documents) |

Non-document rules have no `document_type_code`. Optional on every rule: `blocks_stage` (the
checkpoint the shipment can't pass while the requirement is open), `effective_from` /
`effective_to` (checked against the shipment's ETD), `status: verified | to_verify` (default
`to_verify`; `verified` needs an `https://` source citation) and `verify` (what to check, with
whom). Two rules that become the same row code without asking for the same thing fail validation.
That check runs within one pack: across packs (a starter pack and a workspace pack) the row keeps
one kind (a document's, if a document rule is involved) and the engine logs
`requirement_code_collision`, so don't name a document type `REF_…`, `REG_…` or `STMT_…`.

```yaml
- rule_key: eg.acid
  name: "EG: Advance Cargo Information (ACID) before shipment"
  requirement_kind: reference
  reference_label: ACID
  reference_pattern: "^[0-9]{19}$"
  side: destination
  provider: buyer
  needed_by_stage: booking
  blocks_stage: docs
  status: to_verify
  verify: "ACID length and who obtains it (importer via Nafeza) - confirm with an EG broker"
  source_citation: "https://www.nafeza.gov.eg/ (to verify)"
```

### Document languages

To be written by #141 (Arabic rendering) and #142 (documents in the buyer's language).

### FTA origin rules

To be written by #146 (worksheets engine); starter rules in #153.

### The acceptance case file

To be written by #155 (one case file per home country); the import variant is #161 and the global scenarios are #162.

## 8. Checklist

An E07 country ticket copies this list into its PR and ticks every line.

```markdown
## Country pack checklist (docs/packs/AUTHORING.md)

- [ ] `app/packs/<iso2>/` has only files with data; `pack.py` builds one `CountryPack`, `__init__.py` exports `PACK`
- [ ] Registry import and line added to `app/packs/registry.py`; tariff line data, if any, in `app/packs/tariff_registry.py`
- [ ] Required fields set: `code`, `name`, `default_currency`, `fiscal_year_start_month`, `tariff`
- [ ] `tax_ids`: every national id has a validator; `ChecksumStatus.VERIFIED` only for a published algorithm (that is a check-digit status, not fact provenance)
- [ ] `registrations`, `declarations` (with `schema` for Deep), `incentive_programs`, `realisation`, `record_retention`, `remittance`, `parameters`, `accounting` filled, or the country has none and says so (verified fact), or left empty and listed under "Not done"
- [ ] The nine ADR 0230 facts filled or left empty on purpose: `tax_treatments`, `e_invoice`, `retention`, `customs_value`, `advance_filings`, `calendar`, `residency`, `document_languages`, `numbering`
- [ ] `document_declarations` carry the country's statutory wording (ADR 0124), verbatim where the law gives it
- [ ] Every fact: every fact is `to_verify(...)` with the official source URL and access date in `sources` and a `what=` note; none is marked `verified(...)` (expert sign-off only)
- [ ] Every `to_verify` fact and every TODO-verify marker has an entry in `docs/reference/verify_register.yaml`; `make verify-report` run and `VERIFY.md` committed
- [ ] No invented facts: every unknown left empty
- [ ] Nothing jurisdiction-specific outside `app/packs/<iso2>/` (hard rule 9)
- [ ] `uv run pytest tests/packs -q` passes (includes `problems(pack) == []` for the new pack)
- [ ] Pack unit tests added: validators (synthetic ids), declaration schemas, rules
- [ ] `GET /country-packs/<ISO2>` returns the pack and its facts (test added or extended)
- [ ] `uv run pytest tests/scripts/test_verify_report.py -q` and `make verify-report-check` pass
- [ ] `assert_deep("<ISO2>")` (`tests/packs/deep.py`, ticket #21) passes once it exists on `dev`
- [ ] Lint, types and import boundaries pass (`ruff`, `mypy`, `lint-imports`)
- [ ] The country's 13-step acceptance case file is ticketed separately (#155); linked here
```
