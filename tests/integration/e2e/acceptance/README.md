# The 13-step acceptance test, per home country

A country is **Deep** when the 13-step AI-off acceptance test
(`tests/integration/e2e/test_core_v1_acceptance.py`, plan: `docs/plans/C-acceptance.md`) passes
with it as the home country (GLOBAL_PLAN §2). The steps are shared. Everything
jurisdiction-specific comes from the country's **case**: one file in `cases/`, holding one
`PackCase` (`case.py`). A new country adds only its own case file. It edits no step, no shared
helper and no other case.

This README is the case half of the Deep contract. The pack half, which covers the pack's data,
tiers and `assert_deep`, is
[`docs/packs/AUTHORING.md`](../../../../docs/packs/AUTHORING.md). An E07 country ticket does
both.

```
acceptance/
  case.py            PackCase and its parts (Registration, Declaration, Proceeds, CiChecks, …)
  marks.py           step marks: not_required(reason), xfail(gap_id); the marks check
  cases/__init__.py  discover() -> CASES (every module here, sorted by code; ACCEPTANCE_CASES)
  cases/in_.py       IN_CASE: India (the IN pack)
  cases/de.py        DE_CASE: Germany (the EU pack)
  test_cases.py      the harness's own tests (discovery, selection, marks, payloads, branches)
```

## Run it

```bash
# every case (test ids: test_step_NN_…[IN], …[DE])
EXIMFLOW_REQUIRE_DOCKER=1 DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib \
  uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py
# one case, or a few
ACCEPTANCE_CASES=HK uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py
ACCEPTANCE_CASES=HK,IN uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py
# or by test id (-k IN alone would also match step names containing "in")
uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py -k "[HK]"
```

`ACCEPTANCE_CASES` is comma separated and case-insensitive. A code without a case file is an
error, so a typo never gives you an empty green run. Cases run in code order, each in its own
freshly signed-up workspace, so the order doesn't change any result.

Today there are eight cases (AE, CA, DE, IN, IT, MX, PL, US), and a full run passes 17 steps per case with no marks. Each case passes every step, including step 10c (what
the invoice carries); see `ci_checks` below.

## Add a home country

1. Read the country's pack (`app/packs/<cc>/`) and `GET /country-packs/<cc>`. The case states
   what that pack must do for an exporter. It does not restate the pack.
2. Copy `cases/de.py` (no realisation regime) or `cases/in_.py` (realisation and incentives) to
   `cases/<cc>.py` (`in_.py` because `in` is a Python keyword). Fill in every field below with
   synthetic data. Keep exactly one public `PackCase` per module, and import another case only
   under a private name (`from .de import DE_CASE as _BASE`).
3. Run the case on its own (`ACCEPTANCE_CASES=<CC>`).
   - If a step fails because the product lacks something, record the gap in
     `docs/plans/C-acceptance-gaps.md` and mark the step `xfail("<gap id>: <what>")`.
   - If the country has no equivalent of a step, mark it `not_required("<why>")`. This works
     only where the step has a not-required form; see below.
   - If the shipment's checklist asks for a code the case doesn't cover, step 7 fails and names
     the case and the code. Add it to `supplier_documents`, `advance_filings` or
     `extra_filings`.
4. Run the harness tests: `uv run pytest -q tests/integration/e2e/acceptance`.

Example (what an E07 ticket adds; abbreviated, values illustrative):

```python
# tests/integration/e2e/acceptance/cases/hk.py
HK_CASE = PackCase(
    code="HK", country="HK", country_name="Hong Kong", base_currency="HKD", pack="HK",
    fiscal_year_start_month=4, timezone="Asia/Hong_Kong", …,
    declaration_type="TDEC",
    declaration=Declaration(number=tdec_number, tariff_code="29141100",
                            copy_title="TRADE DECLARATION"),  # no office, no customs rate
    customs_events=(CustomsEvent("lodged", "cleared"), CustomsEvent("exit", "completed")),
    ci_checks=CiChecks(tax_treatment=None, evidence_task=False),  # no VAT/GST in HK
    realisation=False, incentives=(),
    step_marks={"step_11": not_required("no export-proceeds regime in HK")},
)
```

## `PackCase` fields

Required fields describe the exporter and its trade partners. Optional fields default to what a
country without that regime needs, or to "not checked". Each example is the IN case unless
noted.

### The exporter (step 1)

| Field | Type | Meaning | Example |
|---|---|---|---|
| `code` | `str` | The test id (`…[IN]`) and the `ACCEPTANCE_CASES` code: upper-case letters and digits, unique | `"IN"` |
| `country` | `str` | ISO 3166 alpha-2 of the home country: the workspace's country at sign-up | `"IN"` |
| `country_name` | `str` | The country as people write it in a spreadsheet (party and product imports, LC place of expiry) | `"India"` |
| `base_currency` | `str` | ISO 4217 base currency the workspace gets at sign-up | `"INR"` |
| `pack` | `str` | The pack the country resolves to (`GET /registration-types` → `pack`) | `"IN"`; DE: `"EU"` |
| `fiscal_year_start_month` | `int` | The pack's fiscal year start; numbers read `INV/{fy}/0001` | `4`; DE: `1` |
| `timezone` | `str` | IANA zone of the company | `"Asia/Kolkata"` |
| `legal_name` | `str` | The company's legal name (synthetic); its second word is the trade name | `"Synthetic Solvents Exports Private Limited"` |
| `address` | `dict[str, str]` | Registered address (`line1`, `city`, `postal_code`, `country`) | `{"line1": "Plot 12, GIDC Estate", "city": "Vapi", …}` |
| `registrations` | `tuple[Registration, ...]` | The registrations the pack offers and validates, each `Registration(type_code, number, scope=None, valid_to=None)`; numbers must pass the pack's checks | `(Registration("IEC", IEC), Registration("GSTIN", GSTIN, scope="Maharashtra"), …)` |
| `foreign_registrations` | `tuple[Registration, ...]` | Another jurisdiction's registrations: the pack must not offer them and must refuse them (422) | `(Registration("VAT", DE_VAT), Registration("EORI", DE_EORI))` |
| `bank_account` | `dict[str, Any]` | `POST /bank-accounts` body: a USD account in the country's own format (IFSC, IBAN, …) | `{"label": "USD EEFC", "kind": "eefc", "currency": "USD", "routing_type": "IFSC", …}` |

### The trade partners and the money (steps 2 to 6)

| Field | Type | Meaning | Example |
|---|---|---|---|
| `port` | `str` | Port of loading (UN/LOCODE); also the FOB place | `"INNSA"` |
| `buyer_country` | `str` | ISO alpha-2 of the buyer's country (a different country) | `"DE"` |
| `buyer_country_name` | `str` | The buyer's country as written in the party file | `"Germany"`; DE: `"USA"` |
| `buyer_tax_id` | `str` | The buyer's tax id as its country writes it (party import) | `"DE987654328"`; DE: `"12-3456789"` |
| `buyer_port` | `str` | Port of discharge (UN/LOCODE) | `"DEHAM"` |
| `buyer_city` | `str` | The issuing bank's city on the LC | `"Hamburg"` |
| `fx_rate` | `str` | 1 USD in the base currency (costing, open-book invoice) | `"84.00"` |
| `open_buyer` | `OpenBuyer(name, pod, country)` | Step 2b's customer from before EximFlow: one of the step-2 filler parties whose country differs from the home country (the filler names are `<word> <sector> Synthetic <code>`) | `OpenBuyer("Aurora Textiles Synthetic IN", "DEHAM", "Germany")` |
| `costing` | `Costing(unit_cost, inland_origin, export_clearance, origin_terminal)` | Step 3's cost sheet up to FOB, in the base currency (the quotation is priced from it at a 15% margin) | `Costing("80", "25000", "8000", "12000")` |
| `trade_direction` | `"export"` | The journey's direction (open-book shipment, declaration types). The import journey is the next ticket. | `"export"` (default) |

### Customs (steps 7 and 8)

| Field | Type | Meaning | Example |
|---|---|---|---|
| `declaration_type` | `str` | The pack's export declaration type (`GET /customs-declaration-types?country=&direction=export` lists it) | `"SHIPPING_BILL"`; DE: `"EXPORT_DECLARATION"` |
| `declaration` | `Declaration` | How the broker files it. `number` is a function returning a fresh number in the country's format. Also `tariff_code` (the country's own digits), `copy_title` (the title on the broker's copy), and optional `customs_office` and `exchange_rate` (the customs rate of 1 USD; `None` leaves the field out) and `data` / `line_data` (the pack's header and line fields). `Declaration.payload(…)` builds the `POST /customs-declarations` body around the trade's facts. | `Declaration(number=shipping_bill_number, tariff_code="29141100", copy_title="SHIPPING BILL", customs_office="INNSA1", exchange_rate="84.10", data={"sb_type": "drawback", …}, line_data={"scheme_code": "19", …})` |
| `customs_events` | `tuple[CustomsEvent, ...]` | The pack's own events, in order, each with the declaration's status after it. The last one must leave it `completed`. | `(CustomsEvent("leo", "cleared"), CustomsEvent("egm", "completed"))`; DE: `release`, `exit` |
| `supplier_documents` | `tuple[ReceivedDocument, ...]` | Documents the checklist asks for that the manufacturer provides, uploaded as received: `ReceivedDocument(code, title)` | `(ReceivedDocument("SDS", "SAFETY DATA SHEET"), ReceivedDocument("REACH_CONF", …))`; DE: SDS only |
| `advance_filings` | `tuple[Filing, ...]` | Advance filings the checklist lists that another party makes (the carrier, the importer), waived with `reason`: `Filing(code, reason)` | `(Filing("ENS", "Entry summary declaration: filed by the carrier in ICS2"),)`; DE: `ISF` |
| `extra_filings` | `tuple[ExtraFiling, ...]` | Government steps the exporter makes itself that the checklist lists (SA ZATCA clearance, US EEI/ITN): `ExtraFiling(code, handler)`. The `async` handler gets a `ChecklistItem(api, case, code, shipment_id, documents)`. It does the step through the API (as `operations`) and must leave the requirement approved or waived. It registers every document it uploads in `documents`, because step 13 downloads them. | `()` (default); see `test_cases.py::zatca_clearance` |
| `received_references` | `tuple[ReceivedReference, ...]` | References the checklist asks for that another party's filing returns and passes to the exporter (the buyer's ISF transaction number, #132), recorded in step 7 with `POST /shipments/{id}/requirements/{code}/reference`: `ReceivedReference(code, value)` where `code` is the requirement's `REF_<LABEL>`. A mandatory reference the case doesn't cover fails step 7. | `()` (default); DE: `ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFDE000001")` |

Step 7 works through `outstanding_for_customs`. Each code must appear in exactly one of the three
lists; a code that appears twice is refused when the case is built. A code in none of them
fails the step with `case <CC>: the shipment's checklist asks for <code>, which the case covers
nowhere`.

### Proceeds and incentives (steps 2b, 11, 12)

| Field | Type | Meaning | Example |
|---|---|---|---|
| `realisation` | `bool` | The pack tracks realisation of export proceeds. If `False`, the open-book realisation row is refused (2b), the remittance and certificate endpoints refuse (11), and the realisation report is not offered (12). | `True`; DE: `False` (default) |
| `proceeds` | `Proceeds \| None` | Required exactly when `realisation` is true. It says how the country evidences proceeds: see [`Proceeds`](#proceeds-how-a-country-evidences-export-proceeds) below. | `Proceeds(open_book=OpenBookStage("Bank advice", "bank_advice", reference_prefix="FIRA"), remittance={"purpose_code": "P0102", …}, allocation={"port_code": "INNSA1"}, certificate=dgft_ebrc_file, certified_stage="ebrc_issued")` |
| `incentives` | `tuple[Incentive, ...]` | Export incentives claimed on the declaration, each `Incentive(programme, expected_amount, facts, credit_ref, close_blocker="incentive_claims")`. The amount is in the base currency, and `facts` are the declaration facts that make it eligible. The claim must be `eligible`; the early close names `close_blocker`; then the claim goes claimed → received with `credit_ref`. Empty: `GET /incentives` lists nothing. | `(Incentive("RODTEP", "8715.00", {"rodtep_claimed": True}, "SYN-SCRIP-1"), …)`; DE: `()` (default) |

#### `Proceeds`: how a country evidences export proceeds

A country's realisation process has three independent optional parts. Step 11 has one branch
per part, so a country combines the parts it has, and needs no new branch:

- **remittance messages** (India's IRMs): `remittance`, with `allocation`;
- **stages a person records** with a reference (South Africa's authorised dealer reference):
  `recorded_stages`;
- **a certificate file** (India's e-BRC): `certificate`.

| Field | Type | Meaning | Example |
|---|---|---|---|
| `open_book` | `OpenBookStage` | **Required.** The stage step 2b's open-book realisation row is at (see below). | `OpenBookStage("Bank advice", "bank_advice", reference_prefix="FIRA")` |
| `certified_stage` | `str` | **Required.** The realisation's last stage once complete: the certificate's stage, or the last recorded stage. Step 11 ends with every record `("complete", certified_stage)`. | `"ebrc_issued"`; ZA: `"proceeds_sold_or_cfc"` |
| `remittance` | `Mapping[str, str] \| None` | The extra fields of each remittance message (purpose code, bank, branch). Step 11 records one per payment at `remittances` and maps it to the invoice and the declaration. **`None`: the pack has no remittance messages, and step 11 asserts the endpoint refuses (422 `remittances_not_in_pack`).** | `{"purpose_code": "P0102", "bank_code": BANK_CODE, "branch_code": "1234567"}`; ZA: `None` (default) |
| `allocation` | `Mapping[str, str]` | Extra fields on each allocation line (port code). Needs a `remittance`. | `{"port_code": "INNSA1"}`; default `{}` |
| `certificate` | `Callable[[Certificate], UploadFile] \| None` | A function from `Certificate(invoice_ref, declaration_ref, amount, currency, on)` to the `UploadFile` the country's authority publishes. Step 11 imports it at `certificates` and expects it matched. **`None`: the pack has no certificate, and step 11 asserts the import refuses (422 `certificates_not_in_pack`).** | `dgft_ebrc_file`; ZA: `None` (default) |
| `recorded_stages` | `tuple[RecordedStage, ...]` | The stages a person records, in order, on each of the shipment's realisation records (`POST /realisations/{id}/stages` as finance, with `If-Match`, no `occurred_on`: the company's own today). **Empty: nothing is recorded by hand.** | `()` (default); ZA: `(RecordedStage("proceeds_sold_or_cfc", "SYN-AD-ZA"),)` |
| `close_blocker` | `str` | What an early close names as missing until the realisation is complete. | `"realisation_certificate"` (default, for every pack) |
| `remittances` | `str` | The endpoint recording a remittance (or refusing one). | `"/irms"` (default) |
| `certificates` | `str` | The endpoint importing the certificate file (or refusing one). | `"/ebrcs/import"` (default) |

The case is refused when it is built if the parts are inconsistent: `allocation` without a
`remittance`; no remittance, no certificate and no recorded stage (the record could never
complete); no certificate and a last recorded stage other than `certified_stage`; a recorded
stage equal to `open_book.code`; a stage recorded twice.

`OpenBookStage(written, code, reference_prefix=None)`: the stage an open-book realisation row
names (step 2b). The register must then show the entry at that stage.

| Field | Type | Meaning | Example |
|---|---|---|---|
| `written` | `str` | The stage as a spreadsheet writes it (the import matches a stage's code or name, ignoring case, accents and punctuation). | `"Bank advice"`; ZA: `"Export proceeds received"` |
| `code` | `str` | The pack stage the import resolves it to. It can't be the pack's last stage (a complete entry isn't open). | `"bank_advice"`; ZA: `"proceeds_received"` |
| `reference_prefix` | `str \| None` | The prefix of the row's stage reference (`<prefix>-<CC>-OB1`). `None`: the row has no stage reference, as for the payment stage. | `"FIRA"`; ZA: `None` |

`RecordedStage(stage, reference)`: a stage a person records on each realisation record in step 11.

| Field | Type | Meaning | Example |
|---|---|---|---|
| `stage` | `str` | The pack's stage code. The record must reach it. | `"proceeds_sold_or_cfc"` |
| `reference` | `str` | The document's reference; the step sends `<reference>-<n>` for the n-th record (1-based). | `"SYN-AD-ZA"` |

IN (remittances and a certificate):

```python
# in the case: PackCase(…, proceeds=…)
proceeds = Proceeds(
    open_book=OpenBookStage("Bank advice", "bank_advice", reference_prefix="FIRA"),
    remittance={"purpose_code": "P0102", "bank_code": BANK_CODE, "branch_code": "1234567"},
    allocation={"port_code": "INNSA1"},
    certificate=dgft_ebrc_file,
    certified_stage="ebrc_issued",
)
```

ZA-style (recorded stages; ADR 0331): the payment match records `proceeds_received`, then a
person records `proceeds_sold_or_cfc` with the authorised dealer's reference. Step 11 asserts
the remittance and certificate endpoints refuse.

```python
# in the case: PackCase(…, proceeds=…)
proceeds = Proceeds(
    open_book=OpenBookStage("Export proceeds received", "proceeds_received"),
    recorded_stages=(RecordedStage("proceeds_sold_or_cfc", "SYN-AD-ZA"),),
    certified_stage="proceeds_sold_or_cfc",
)
```

Step 11 has four forms, and `test_cases.py` covers the ones that IN and DE don't run:

| Realisation | Incentives | Step 11 |
|---|---|---|
| no | no | The not-required form (`not_required` is required, see step marks), as in DE. |
| no | yes | The remittance and certificate endpoints refuse, the claims are made, the early close names the claims, and the credits come in. |
| yes | no | The remittances are mapped (or refused), `GET /incentives` is empty, the early close names the certificate, the recorded stages are recorded, and the certificate is matched (or refused). `test_cases.py` covers both the IN-style and the ZA-style proceeds. |
| yes | yes | All of it, as in IN. |

### What the invoice carries (step 10c) and pack facts (step 7)

| Field | Type | Meaning | Example |
|---|---|---|---|
| `ci_checks` | `CiChecks(tax_treatment, evidence_task, gap=None)` | **Required.** What the step-10 commercial invoice must carry in this country. `tax_treatment` is the treatment code it is issued under (`None`: the pack states none), and must also appear in the finalise snapshot. `evidence_task` says whether a "Collect proof of export" task opens for it. Step 10c checks both. The invoice-tax work (E06 #53, #60, #69) has landed, so `gap` defaults to `None`. A case whose country still lacks something here sets `gap=xfail("<gap id>: …")` (strict). Nothing after 10c needs the step, so such an xfail hides no other step. | `CiChecks("EXPORT_LUT", evidence_task=True)`; DE: `CiChecks("EXPORT_EXEMPT", evidence_task=True)` |
| `pack_facts` | `PackFacts(tax_treatment, treatment_evidence, ci_languages)` | **Pack facts the case expects.** Step 7 checks them against `GET /country-packs/{country}`, not against the invoice. `tax_treatment` is an export treatment code the pack must state (`None`: the pack states no export treatment). `treatment_evidence` says whether that treatment carries an evidence rule; the check runs both ways. `ci_languages` are the languages the pack's `CI` document-language rule requires (`()`: none). Every field defaults to "not checked" (`UNCHECKED`), which is what IN and DE use. | `PackFacts(tax_treatment="EXPORT_LUT", treatment_evidence=True)` |

### Step marks

| Field | Type | Meaning | Example |
|---|---|---|---|
| `step_marks` | `Mapping[str, Mark]` | Step name (`step_11`, `step_02b`: the prefix of the test function) → `not_required(reason)` or `xfail(gap_id)` | DE: `{"step_11": not_required("the EU pack has no realisation regime and no export incentive")}` |

**`xfail(gap_id)`**

- It turns into `pytest.mark.xfail(strict=True, reason=gap_id)` on that step, for that case
  only. Use it when the product is missing something the country needs.
- `gap_id` must start with a ticket or gap reference, else the case doesn't build:
  - `E07-<CC>-<n>: <what>`: epic, country and gap number, recorded in
    `docs/plans/C-acceptance-gaps.md`
  - `E06-#53/#60 <what>`: an epic and its tickets
  - `#155 <what>` or `G5 <what>`
- Because the mark is strict, the run fails once the gap closes, and the mark must come off.
- A failing step skips every step that needs it (`j.needs`), so mark the narrowest step you
  can. The marks check warns (`StepSkipsLaterSteps`) and lists the hidden steps when an xfail
  sits on a step others need.

**`not_required(reason)`**

- It means the country has no equivalent of the step. The step still runs, in its not-required
  form, and asserts what the pack says: the screens refuse, nothing is pending, the journey
  carries on.
- Only steps that define such a form accept it. Today that is **`step_11`**. The mark is
  required exactly when the case has `realisation=False` and `incentives=()`.
- In that form step 11 asserts the following:
  - `GET /country-packs/{cc}` has no `realisation` and no `remittance`.
  - The remittance endpoint refuses with 422 `remittances_not_in_pack`.
  - The certificate import refuses with 422 `certificates_not_in_pack`.
  - There are no realisations and no incentive claims.
  - The regulatory track is complete, and the shipment closes once paid.

The test module runs the marks check when it is imported, so a bad mark fails collection before
any step runs. Three things are errors: an unknown step, `not_required` on a step without that
form, and a mark that disagrees with the case's facts.

## Known follow-ups: literals still in the shared steps

These literals stay in the shared steps for now. They hold for IN and DE. A country that needs
something else moves the literal behind a case field in its own ticket. It must not edit the
literal in place.

| Where | Literal | Why it is still shared |
|---|---|---|
| Step 2 `counterparts` | The carrier's country `"Denmark"` | The shipping line is abroad for every exporter; this isn't the home country's data. |
| Step 2 `party_rows` | `FILLER_COUNTRIES` (Germany, India, USA, …) and the filler `default_currency` cycle (EUR, USD, INR) | These are filler parties. `open_buyer` must name one of them in a country other than home; each country's ticket checks that it exists. |
| Step 11 `refuse_remittances` | Refusal probe body `purpose_code: "P0102"`, `bank_code: "X"` | The step asserts the refusal (`remittances_not_in_pack`); the body only has to be a well-formed remittance. |
| Step 11 | `j.records["ebrc"]`, `"inward_remittance"`, `"realisation_certificate"` subject types | These are the product's record names, not the country's. |
