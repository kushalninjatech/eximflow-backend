# The 13-step acceptance test, per home country

A country is **Deep** when the 13-step AI-off acceptance test
(`tests/integration/e2e/test_core_v1_acceptance.py`, plan: `docs/plans/C-acceptance.md`) passes
with it as the home country (GLOBAL_PLAN §2). The steps are shared; everything
jurisdiction-specific comes from the country's **case**: one file in `cases/`, holding one
`PackCase` (`case.py`). A new country adds only its own case file. It edits no step, no shared
helper and no other case.

```
acceptance/
  case.py          PackCase and its parts (Registration, Declaration, Proceeds, …)
  marks.py         step marks: not_required(reason), xfail(gap_id)
  cases/__init__.py  discover() -> CASES (every module here, sorted by code; ACCEPTANCE_CASES)
  cases/in_.py     IN_CASE: India (the IN pack)
  cases/de.py      DE_CASE: Germany (the EU pack)
  test_cases.py    the harness's own tests (discovery, selection, marks, payloads)
```

## Run it

```bash
# every case (test ids: test_step_NN_…[IN], …[DE])
EXIMFLOW_REQUIRE_DOCKER=1 DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib \
  uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py
# one case, or a few
ACCEPTANCE_CASES=HK uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py
ACCEPTANCE_CASES=HK,IN uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py
# or by test id
uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py -k "[HK]"
```

`ACCEPTANCE_CASES` is comma separated and case-insensitive. A code without a case file is an
error, so a typo never gives you an empty green run. Cases run in code order, each in its own
freshly signed-up workspace, so the order doesn't change any result.

## Add a home country

1. Read the country's pack (`app/packs/<cc>/`) and `GET /country-packs/<cc>`. The case states
   what that pack must do for an exporter. It does not restate the pack.
2. Copy `cases/de.py` (no realisation regime) or `cases/in_.py` (realisation and incentives) to
   `cases/<cc>.py` (`in_.py` because `in` is a Python keyword) and fill in every field below with
   synthetic data. Keep exactly one public `PackCase` per module. Import another case only under
   a private name (`from .de import DE_CASE as _BASE`).
3. Run the case on its own (`ACCEPTANCE_CASES=<CC>`). If a step fails because the product lacks
   something, record the gap in `docs/plans/C-acceptance-gaps.md` and mark the step
   `xfail("<gap id>: <what>")`. If the country has no equivalent of a step, mark it
   `not_required("<why>")` (only where the step has that form, see below).
4. Run the harness tests: `uv run pytest -q tests/integration/e2e/acceptance`.

Example (what an E07 ticket adds; abbreviated, values illustrative):

```python
# tests/integration/e2e/acceptance/cases/hk.py
HK_CASE = PackCase(
    code="HK", country="HK", country_name="Hong Kong", base_currency="HKD", pack="HK",
    fiscal_year_start_month=4, timezone="Asia/Hong_Kong", …,
    declaration_type="TDEC",
    declaration=Declaration(number=tdec_number, customs_office="HKHKG", exchange_rate="7.80",
                            tariff_code="29141100", copy_title="TRADE DECLARATION"),
    customs_events=(CustomsEvent("release", "cleared"), CustomsEvent("exit", "completed")),
    realisation=False, incentives=(), tax_treatment=None,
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
| `declaration` | `Declaration` | How the broker files it. `number` is a function returning a fresh number in the country's format. Also `customs_office`, `exchange_rate` (the customs rate of 1 USD), `tariff_code` (the country's own digits), `copy_title` (the title on the broker's copy), and optional `data` / `line_data` (the pack's header and line fields). `Declaration.payload(…)` builds the `POST /customs-declarations` body around the trade's facts. | `Declaration(number=shipping_bill_number, customs_office="INNSA1", exchange_rate="84.10", tariff_code="29141100", copy_title="SHIPPING BILL", data={"sb_type": "drawback", …}, line_data={"scheme_code": "19", …})` |
| `customs_events` | `tuple[CustomsEvent, ...]` | The pack's own events, in order, each with the declaration's status after it. The last one must leave it `completed`. | `(CustomsEvent("leo", "cleared"), CustomsEvent("egm", "completed"))`; DE: `release`, `exit` |
| `supplier_documents` | `tuple[ReceivedDocument, ...]` | Documents the checklist asks for that the manufacturer provides, uploaded as received: `ReceivedDocument(code, title)` | `(ReceivedDocument("SDS", "SAFETY DATA SHEET"), ReceivedDocument("REACH_CONF", …))`; DE: SDS only |
| `advance_filings` | `tuple[Filing, ...]` | Advance filings the checklist lists that another party makes (the carrier, the importer), waived with `reason`: `Filing(code, reason)` | `(Filing("ENS", "Entry summary declaration: filed by the carrier in ICS2"),)`; DE: `ISF` |

Step 7 works through `outstanding_for_customs`. A code in neither list fails the step, so the
two lists must cover what the pack's checklist asks for.

### Proceeds and incentives (steps 2b, 11, 12)

| Field | Type | Meaning | Example |
|---|---|---|---|
| `realisation` | `bool` | The pack tracks realisation of export proceeds. If `False`, the open-book realisation row is refused (2b), the remittance and certificate screens refuse (11), and the realisation report is not offered (12). | `True`; DE: `False` (default) |
| `proceeds` | `Proceeds \| None` | Required exactly when `realisation`. It holds how the country evidences proceeds: `remittance` (extra `POST /irms` fields), `allocation` (extra fields per allocation line), `certificate` (a function from `Certificate(invoice_ref, declaration_ref, amount, currency, on)` to the `UploadFile` its authority publishes, imported at `POST /ebrcs/import`) and `certified_stage` (the realisation stage once matched). | `Proceeds(remittance={"purpose_code": "P0102", …}, allocation={"port_code": "INNSA1"}, certificate=dgft_ebrc_file, certified_stage="ebrc_issued")` |
| `incentives` | `tuple[Incentive, ...]` | Export incentives claimed on the declaration, each `Incentive(programme, expected_amount, facts, credit_ref)`. The amount is in the base currency. `facts` are the declaration facts that make it eligible. The claim must be `eligible`, then goes claimed → received with `credit_ref`. Empty: `GET /incentives` lists nothing. | `(Incentive("RODTEP", "8715.00", {"rodtep_claimed": True}, "SYN-SCRIP-1"), …)`; DE: `()` (default) |

### Pack facts the case expects (step 7, checked against `GET /country-packs/{country}`)

These default to `UNCHECKED` (or `False`), which is today's behaviour for IN and DE: nothing is
checked. Set them when the country's ticket states the fact. The CI doesn't print a tax treatment
or open an evidence task yet (invoice-tax, ADR 0231; document languages, ADR 0243). For now the
step checks that the pack states what the case expects. When those features land, the check
moves onto the CI.

| Field | Type | Meaning | Example |
|---|---|---|---|
| `tax_treatment` | `str \| None \| UNCHECKED` | A code: the pack states an export tax treatment with it. `None`: the pack states no export tax treatment. | `"EXPORT_LUT"`; HK: `None` |
| `evidence_task` | `bool` | Only with a `tax_treatment` code: whether that treatment carries an evidence rule (proof of export, from which the evidence task is made). The check runs both ways. | `True` |
| `document_languages` | `tuple[str, ...] \| UNCHECKED` | The languages the pack requires on the commercial invoice (its `CI` document-language rule), as ISO 639 codes. `()`: the pack states none. | `("en",)` |

### Step marks

| Field | Type | Meaning | Example |
|---|---|---|---|
| `step_marks` | `Mapping[str, Mark]` | Step name (`step_11`, `step_02b`: the prefix of the test function) → `not_required(reason)` or `xfail(gap_id)` | DE: `{"step_11": not_required("the EU pack has no realisation regime and no export incentive")}` |

- **`xfail(gap_id)`** turns into `pytest.mark.xfail(strict=True, reason=gap_id)` on that step,
  for that case only. Use it when the product is missing something the country needs. Name the
  gap as `E07-<CC>-<n>: <what>` and record it in `docs/plans/C-acceptance-gaps.md`. Because the
  mark is strict, the run fails once the gap closes, and the mark must come off. The steps after
  an xfailed step are skipped, so mark the narrowest step you can.
- **`not_required(reason)`** means the country has no equivalent of the step. The step still
  runs, in its not-required form, and asserts what the pack says: the screens refuse, nothing is
  pending, the journey carries on. Only steps that define such a form accept it. Today that is
  **`step_11`** (proceeds and incentives). There the mark is required exactly when the case has
  `realisation=False` and `incentives=()`, and the step then asserts the following:
  `GET /country-packs/{cc}` has no `realisation` and no `remittance`, `POST /irms` is refused
  with 422 `remittances_not_in_pack`, `POST /ebrcs/import` is refused with 422
  `certificates_not_in_pack`, there are no realisations or incentive claims, the regulatory
  track is complete, and the shipment closes once paid. A country that has only one of the two
  regimes runs step 11's full form, and the missing part asserts its own "not required" checks.

The test module checks every case's marks at collection: an unknown step, `not_required` on a
step without that form, or a mark that disagrees with the case's facts is a collection error.
