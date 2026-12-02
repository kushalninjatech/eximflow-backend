# 0230 · Pack framework v2: facts with provenance

- Status: accepted
- Date: 2026-12-02
- Implements: GLOBAL_PLAN §5.1 (wave G1, `pack-framework`)
- Extends: ADR 0012 (pack framework), 0018 (reference-data posture), 0105 (effective-dated pack
  data)
- Related: 0068 (retention on deletion), 0069 (cells), 0081 (`x-screens`), 0127 (VERIFY register,
  pack coverage); consumers 0231 (invoice-tax), 0232 (calendars), 0233 (retention-residency),
  0236 (import-core), 0243 (doc-languages)

## Context

Going global is mostly pack data (GLOBAL_PLAN §1). Before this change a pack could express tax
ids, tariff digits, declarations, incentives, realisation and parameters. It could not express
the facts that waves G1–G5 need: invoice tax treatments and their legends, e-invoice schemes,
retention per record type, customs value and import levies, advance filings, the business
calendar, residency, document languages and numbering. 290 of the researched facts are
unverified (`docs/product/research/global/UNVERIFIED.md`), so each fact must also say where it
comes from and whether it has been checked.

## Decision

### 1. Nine optional, data-only fields on `CountryPack`

The types live in `app/packs/facts.py`; the fields are on `CountryPack` (`app/packs/base.py`). All
default to empty, so a pack states only what it knows. **Empty means "the pack states nothing
yet", never "no such rule".**

| Field | Type | Holds | Consumer |
|---|---|---|---|
| `tax_treatments` | `tuple[TaxTreatment, ...]` | Code, kind (`tax` or `export_control`), effect (`zero_rated`, `exempt`, `reverse_charge`, `taxed`), direction, destinations (`domestic`, `special_zone`, `union`, `abroad`), buyer registered, condition in words, legal basis, legend (+ `legend_required`, `legend_verbatim`), required seller registrations, buyer tax ids, extra invoice fields, e-invoice scheme code, evidence rule (documents, deadline, consequence) | invoice-tax (0231) |
| `e_invoice` | `tuple[EInvoiceScheme, ...]` | Scheme code and name, who issues it, supplies in scope, reference label and pattern, phases (start date, scope in words, threshold + currency), issue deadline, foreign buyer/supplier placeholder ids, self-billed imports | invoice-tax (0231) |
| `retention` | `tuple[RetentionRule, ...]` | Per record class: years, start event, legal basis, the product's document types, direction | retention-residency (0233) |
| `customs_value` | `tuple[CustomsValueRule, ...]` | Value basis (CIF, CFR, FOB), description, legal basis, ordered import levies (base = customs value and earlier levies; rate or the tariff's), specific-duty basis | import-core (0236) |
| `advance_filings` | `tuple[AdvanceFiling, ...]` | Code, name, direction, who files, system, which goods; deadlines per mode and variant, either hours before an event (loading, departure, arrival, border arrival, export, handover) or the end of a day relative to it, optionally only for some origins | import-core (0236), calendars (0232) |
| `calendar` | `tuple[PackCalendar, ...]` | Weekend days, holiday source, ISO country and ISO 3166-2 subdivision of the holidays. No holiday dates and no business-day arithmetic | calendars (0232) |
| `residency` | `Residency \| None` | Suggested cells (product plan, GLOBAL_PLAN §5.8) and rules: records-in-country, how to get authorisation, duties the tenant owes as controller | retention-residency (0233) |
| `document_languages` | `tuple[DocumentLanguageRule, ...]` | Document (type code or `RECORDS`), required ISO 639 languages, conclusive language, whether translations are allowed | doc-languages (0243) |
| `numbering` | `tuple[NumberingRule, ...]` | Document, rule in words, pattern and/or maximum length, example | invoice-tax (0231) |

Packs stay pure (ADR 0012, import-linter): `facts.py` imports only `app.core`. Regular expressions
are compiled patterns; amounts are `Decimal`; dates are `date`.

### 2. Provenance and status on every fact

Every fact (`PackFact`: the rows above plus nested evidence rules and import levies) carries a
`Provenance`: `sources` (citations or URLs from the research docs), `status` and `verify`.

- `verified`: read on a primary source (statute, regulation, gazette, the authority's guidance).
  At least one source is an `https://` URL; `verify` is empty.
- `to_verify`: a secondary source, prior knowledge, or a modelling assumption. `verify` says
  what to check. The API shows it so the UI can mark the fact "to verify".

ADR 0018 posture: a pack loads only facts that are verified or explicitly to verify, and never
invents one; where the research has no fact, the field stays empty. Rules for this wave:

- **Deep packs (IN, EU, US)** load verified facts and the research's unverified ones as
  `to_verify`.
- **Standard packs** load verified facts only. One exception: a retention period the research
  verified whose **start event** the source doesn't state is loaded as `to_verify`, starting at
  the end of the calendar year (the later, record-keeping side), and says so.
- Legends from GLOBAL_PLAN §5.3 are verbatim: CGST Rule 46 (both endorsements), EU "Reverse
  charge" (art. 226(11a)), US Destination Control Statement (15 CFR 758.6(a)(1)). Where the law
  asks only for a *reference* (EU art. 226(11)), the legend is EximFlow's wording citing the
  provision and `legend_verbatim` is false.
- A treatment's provenance covers its own fields; its evidence rule has its own (IN: the Rule 46
  legend is verified, the Rule 96A three-month export window is to verify).

### 3. Effective dates and member states

- Facts are effective-dated like ADR 0105 parameters: `effective_from`/`effective_to`, inclusive,
  `None` open-ended; `in_force(on)`. Lookups take an optional date: `tax_treatment(code, on)`,
  `e_invoice_scheme(code, on)`, `calendar_on(on)`, `customs_value_on(on)`. A phased roll-out
  (thresholds by date) is `EInvoiceScheme.phases`, not separate rows.
- A fact is unique by its key (kind + code, or kind alone for calendar and customs value, or kind
  + document for languages and numbering) and member state; rows sharing a key must not have
  overlapping windows. A rule that changes adds a row that starts the day after the old one ends.
- EU pack facts may name a `member_state`. `CountryPack.narrowed_to(code)` keeps union-wide rows
  and that state's; `eu.for_member_state` uses it and also fills the calendar's holiday country
  (`XI` → `GB`, subdivision `GB-NIR`). `GET /country-packs/EU` shows every row with its member
  state; `GET /country-packs/DE` shows the union's and Germany's. Where two retention rows cover a
  document type, the longest applies.

### 4. Mapping to the product's document types

`RetentionRule.document_types` and evidence documents name document type codes from the
`document_types` registry. The mapping is the product's reading of the source, applied only
where the source names the class: invoices → `CI`; customs declarations and documents →
`CUSTOMS_DEC`; accounting vouchers → `CI`, `FREIGHT_INV`, `PAYMENT_ADVICE`; transport documents →
`BL`, `SWB`, `AWB`, `CMR`; "all business/transaction records" → `TRADE_RECORD_TYPES`. Books,
letters and unspecified classes map to none. The mapping is reviewed at expert sign-off (G5).

### 5. API

`GET /country-packs/{code}` (SET-11, `x-screens` per ADR 0081) returns the nine fields as typed
schemas (`app/schemas/country_pack.py`), each fact with `status`, `sources`, `verify`, its window,
`current` (in force on the workspace's date) and `member_state`. The mapping is
`app/services/pack_facts.py`. Unknown codes stay a 404 problem. `GET /country-packs` returns
summaries and is unchanged.

### 6. What the core may and may not read

May:
- read the typed fields through the pack (`get_pack(...)`, the lookups above) or the API;
- pick a treatment by code, print its legend, check its required registrations, buyer ids and
  e-invoice reference (invoice-tax);
- compute deadlines from structured fields (`Deadline`, `FilingDeadline`, `StartEvent`) and the
  calendar's weekend and holiday country (calendars, import-core);
- keep documents for the longest retention row covering their type (retention-residency);
- compute import levies in order from `ImportLevy.base` (import-core).

May not:
- branch on a pack's code or country (hard rule 9): behaviour comes from the data;
- parse `rule`, `notes`, `legal_basis`, `applies_when` or `scope` text: they are for people;
- read an empty field as "no such rule";
- block a user on a `to_verify` fact without showing it as "to verify" (GLOBAL_PLAN §2: a blocking
  rule in a Deep pack needs sign-off, G5);
- file, clear or report anything with an authority: e-invoice references are recorded, never
  obtained (owner decision 3); declarations stay drafts.

`CountryPack.record_retention` (ADR 0068) remains the rule a workspace deletion applies today;
retention-residency (0233) derives it from `retention` and raises `_global`'s default. Until
then the record-keeping depth in `app/packs/coverage.py` (ADR 0127) keeps describing
`record_retention`, because that is what deletion does; the two move together.

### 7. The pack contents test, and how later waves add data

`tests/packs/pack_contents.py` (`problems(pack)`) is data-driven and
`tests/packs/test_pack_facts.py` runs it over every registered pack and several member-state
specialisations. It checks that:
- every fact has a source and a status, a verified fact cites a URL, and a fact to verify says
  what to check;
- codes are UPPER_SNAKE and unique within a pack, and rows sharing a key don't overlap in time;
- legends are present when a treatment requires one, and an export-control legend has no tax
  effect;
- retention years are positive and the start event is known;
- registrations, buyer ids and e-invoice schemes a treatment names exist in the pack;
- document types are known (an integration test checks them against the database), currencies
  are ISO 4217, cells are known, member states appear only in the EU pack, and the calendar is
  the pack's own country;
- copy never says "agent" or "TODO".

Facts also refuse inconsistent values when built (`__post_init__`), so a bad row fails at import.

To add data (G2–G5): put the rows in `app/packs/<pack>/facts.py`, wire them into the pack's
`CountryPack(...)`, cite the research URL, and run `pytest tests/packs`. A fact added as
`to_verify` also needs an entry (or a `data:` anchor on an existing one) in
`docs/reference/verify_register.yaml` and a regenerated `VERIFY.md` (`make verify-report`);
`tests/scripts/test_verify_report.py` names the missing key. A new pack also needs a
registry line; a new document type needs its migration and a line in `KNOWN_DOCUMENT_TYPES`; a
new cell needs `KNOWN_CELLS`. GB and SG (G2) get their own `facts.py` the same way.

## Consequences

- 90 facts on 2 Dec 2026: 70 verified, 20 to verify (IN 10/6, EU 12/6, US 9/2, KR 8/0, JP 8/1,
  CA 7/0, VN 5/2, CN 2/1, ZA 2/1, EG 2/0, BD 1/1, AE, TH, KE, NG 1/0 each; MX, ID, MA only a
  suggested cell). Every pack but `_global` suggests a cell.
- Findings for later agents:
  - DE invoices are accounting vouchers kept **8** years (AO §147(3), after BEG IV); customs
    documents and books are 10. The retention-residency acceptance line "customs documents and
    invoices 10 years" holds for France (10 years from the close of the financial year), not for
    Germany.
  - IN invoices already print a Rule 46 endorsement through document declarations (ADR 0124,
    `app/packs/in_/documents.py`, register item IN-RULE46-ENDORSEMENT) in a shortened form
    ("SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING ... (LUT ARN ...)"). The
    verified wording (Notification 17/2017-Central Tax), which the `EXPORT_LUT` and
    `EXPORT_IGST_PAID` legends carry, begins "SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT OR SEZ
    DEVELOPER FOR AUTHORISED OPERATIONS". invoice-tax (0231) should print the treatment's legend
    and retire the declaration or derive it from the treatment, so an invoice never carries two
    endorsements.
  - CN's import-VAT base (customs value + duty + consumption tax, VAT Law art. 14) is verified, but
    the CIF basis is not, so CN has no customs-value row yet.
  - The EU export exemption (art. 146) is to verify only because EUR-Lex returned empty pages;
    the invoice-reference rule (art. 226(11)) is verified.
- The open items are the `verify` notes of the 20 facts to verify. The API lists them, and the
  VERIFY register (ADR 0127) lists them for the owner's experts: `scripts/verify_report.py`
  collects every `to_verify` fact under a stable key (`CountryPack.keyed_facts`, e.g.
  `pack:IN:retention:CUSTOMS_RECORDS`, `pack:EU:retention:BUSINESS_RECORDS:NL`), so a fact added
  as to verify without a register entry fails `make check`.
