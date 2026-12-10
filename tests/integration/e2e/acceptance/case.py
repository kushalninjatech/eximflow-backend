"""`PackCase`: one home country's exporter for the 13-step acceptance test, and everything
jurisdiction-specific the shared steps read from it. The trade itself (16 t of acetone,
USD 20,000 FOB, 30% advance, 70% under a sight LC) is the same for every country.

Every field is documented in `README.md` next to this file. The rule: a step never writes a
country's literal; it reads it from the case, so a new country adds only `cases/<cc>.py`.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, Protocol

from tests.integration.e2e.acceptance.marks import STEP, Mark, XFail, xfail

_CODE = re.compile(r"[A-Z]{2}[A-Z0-9]*")


class Unchecked(enum.Enum):
    """A pack fact the case doesn't state (the step checks nothing)."""

    UNCHECKED = "unchecked"


UNCHECKED = Unchecked.UNCHECKED


@dataclass(frozen=True)
class Registration:
    type_code: str
    number: str
    scope: str | None = None
    valid_to: str | None = None


@dataclass(frozen=True)
class OpenBuyer:
    """The customer whose business predates EximFlow (step 2b): a party of the step-2 file in
    another country than the exporter, its port of discharge and its country as written."""

    name: str
    pod: str
    country: str


@dataclass(frozen=True)
class Costing:
    """The cost sheet up to FOB (step 3), in the exporter's base currency."""

    unit_cost: str
    inland_origin: str
    export_clearance: str
    origin_terminal: str


@dataclass(frozen=True)
class CustomsEvent:
    """One event the customs broker records on the declaration and the status after it."""

    kind: str
    status: str


@dataclass(frozen=True)
class Declaration:
    """The pack's export declaration as the broker files it (step 8). `payload` builds the
    `POST /customs-declarations` body from the shared facts of the trade."""

    number: Callable[[], str]  # a fresh declaration number in the country's format
    tariff_code: str  # the line's tariff number at the country's own digits
    copy_title: str  # what the broker's copy is called (SHIPPING BILL, EAD, …)
    customs_office: str | None = None  # None: the declaration names no office (HK TDEC)
    exchange_rate: str | None = None  # the customs rate of 1 USD; None: the pack takes none
    data: Mapping[str, Any] | None = None  # the pack's header fields, when it has any
    line_data: Mapping[str, Any] | None = None  # the pack's line fields, when it has any

    def payload(
        self, *, shipment_id: str, type_code: str, on: date, currency: str, value: str,
        line: Mapping[str, Any],
    ) -> dict[str, Any]:  # fmt: skip
        body: dict[str, Any] = {
            "shipment_id": shipment_id,
            "type_code": type_code,
            "declaration_date": on.isoformat(),
            "currency": currency,
            "value": value,
            "number": self.number(),
        }
        if self.customs_office is not None:
            body["customs_office"] = self.customs_office
        if self.exchange_rate is not None:
            body["exchange_rate"] = self.exchange_rate
        if self.data is not None:
            body["data"] = dict(self.data)
        full_line = {**line, "tariff_code": self.tariff_code}
        if self.line_data is not None:
            full_line["data"] = dict(self.line_data)
        body["lines"] = [full_line]
        return body


@dataclass(frozen=True)
class ReceivedDocument:
    """A document the manufacturer provides, uploaded as received (step 7)."""

    code: str
    title: str


@dataclass(frozen=True)
class Filing:
    """An advance filing another party makes (the carrier, the importer): the shipment's
    checklist lists it and the exporter waives it with `reason` (step 7)."""

    code: str
    reason: str


@dataclass(frozen=True)
class ReceivedReference:
    """A reference another party's filing returns (the importer's ISF transaction number) that
    the exporter is given and records on the shipment's checklist (step 7, #132)."""

    code: str  # the requirement's code: REF_<LABEL>
    value: str


class StepApi(Protocol):
    """The API as the acceptance test calls it (`Api` in the test module), for case handlers."""

    async def call(
        self, method: str, url: str, body: Any = None, *, as_: str = "owner", code: int = 200,
        version: int | None = None, params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any: ...  # fmt: skip

    async def upload(
        self, url: str, name: str, data: bytes, media: str, form: dict[str, str] | None = None,
        *, as_: str = "owner", code: int = 201, method: str = "POST",
    ) -> Any: ...  # fmt: skip


@dataclass(frozen=True)
class ChecklistItem:
    """What an extra filing's handler gets (step 7): the API, the case, the checklist code and
    the shipment. Register every document it uploads in `documents` (step 13 downloads it)."""

    api: StepApi
    case: PackCase
    code: str
    shipment_id: str
    documents: dict[str, str]


@dataclass(frozen=True)
class ExtraFiling:
    """A government step the exporter itself makes that the checklist lists (SA ZATCA
    clearance, US EEI/ITN): `handler` does it through the API (as operations) and leaves the
    requirement approved or waived."""

    code: str
    handler: Callable[[ChecklistItem], Awaitable[None]]


@dataclass(frozen=True)
class Certificate:
    """The facts a realisation certificate states (step 11)."""

    invoice_ref: str
    declaration_ref: str
    amount: Decimal
    currency: str
    on: date


@dataclass(frozen=True)
class UploadFile:
    name: str
    content: bytes
    media_type: str


# The product's remittance and realisation-certificate endpoints: where a pack with a regime
# records them, and what a pack without one must refuse.
REMITTANCES = "/irms"
CERTIFICATES = "/ebrcs/import"


@dataclass(frozen=True)
class OpenBookStage:
    """The stage an open-book realisation row names (step 2b): as a spreadsheet writes it, the
    pack stage the import resolves it to, and the prefix of the row's stage reference (None: the
    row has no stage reference, e.g. when the stage is the payment stage)."""

    written: str
    code: str
    reference_prefix: str | None = None


@dataclass(frozen=True)
class RecordedStage:
    """A realisation stage a person records on each of the shipment's realisation records
    (step 11) with the document's reference: `POST /realisations/{id}/stages`."""

    stage: str
    reference: str  # the step sends f"{reference}-{n}" for the n-th record (1-based)


@dataclass(frozen=True, kw_only=True)
class Proceeds:
    """How the country evidences export proceeds (steps 2b and 11), when it tracks realisation.
    Three independent optional parts, each with its own branch in step 11:

    - `remittance`: the pack's remittance messages (India's IRMs), mapped to the invoice with
      the `allocation` fields; None: step 11 asserts the remittance endpoint refuses.
    - `recorded_stages`: stages a person records on each realisation record with a reference
      (South Africa's authorised dealer reference).
    - `certificate`: the file the country's authority publishes (India's e-BRC), imported and
      matched; None: step 11 asserts the certificate import refuses.

    `open_book` is the stage the open-book realisation row is at (step 2b), and
    `certified_stage` the realisation's last stage once complete (the certificate's stage, or
    the last recorded stage)."""

    open_book: OpenBookStage  # step 2b's open-book realisation row
    certified_stage: str  # the realisation's last stage once complete
    remittance: Mapping[str, str] | None = None  # extra fields of each remittance (purpose code)
    allocation: Mapping[str, str] = field(default_factory=dict)  # extra allocation fields
    certificate: Callable[[Certificate], UploadFile] | None = None  # the certificate file
    recorded_stages: tuple[RecordedStage, ...] = ()  # stages a person records (step 11)
    close_blocker: str = "realisation_certificate"  # in the early close's `missing`
    remittances: str = REMITTANCES  # endpoint recording a remittance
    certificates: str = CERTIFICATES  # endpoint importing the certificate file

    def __post_init__(self) -> None:
        if self.allocation and self.remittance is None:
            raise ValueError("allocation fields need a remittance")
        if self.remittance is None and self.certificate is None and not self.recorded_stages:
            raise ValueError("proceeds need evidence: a remittance, a certificate or a stage")
        stages = [s.stage for s in self.recorded_stages]
        if self.certificate is None and (not stages or stages[-1] != self.certified_stage):
            raise ValueError(
                f"without a certificate, the last recorded stage is the certified stage"
                f" ({self.certified_stage}): {stages}"
            )
        if self.open_book.code in stages:
            raise ValueError(f"the open-book stage is not recorded again: {self.open_book.code}")
        if len(stages) != len(set(stages)):
            raise ValueError(f"a stage is recorded twice: {stages}")


@dataclass(frozen=True)
class Incentive:
    """An export incentive claimed on the declaration (step 11), in the base currency."""

    programme: str
    expected_amount: str
    facts: Mapping[str, Any]  # the declaration facts that make it eligible
    credit_ref: str  # the scrip or scroll reference when it is credited
    close_blocker: str = "incentive_claims"  # in the early close's `missing` until credited


@dataclass(frozen=True)
class PackFacts:
    """What the case expects the country pack to state (`GET /country-packs/{country}`,
    checked in step 7). These are pack facts, not what the invoice carries: that is
    `CiChecks`. Every field defaults to "not checked"."""

    tax_treatment: str | Unchecked | None = UNCHECKED  # an export treatment code; None: none
    treatment_evidence: bool = False  # that treatment carries an evidence rule
    ci_languages: tuple[str, ...] | Unchecked = UNCHECKED  # the CI's required languages

    @property
    def stated(self) -> bool:
        return self.tax_treatment is not UNCHECKED or self.ci_languages is not UNCHECKED


# The gap step 10c carried until the invoice-tax work landed: invoice tax treatment (#53), the
# finalise checks and snapshot (#60), the evidence tasks (#69). Closed; kept for a case that
# needs it again.
INVOICE_TAX_GAP = xfail("E06-#53/#60/#69: invoice tax treatment and proof-of-export task")


@dataclass(frozen=True)
class CiChecks:
    """What the commercial invoice (the step-10 invoice record) must carry in this country
    (step 10c): the tax treatment it is issued under and, when that treatment needs proof of
    export, the evidence task. `gap` makes the step a strict xfail for one case; the invoice-tax
    work (#53, #60, #69) has landed, so no case carries it by default."""

    tax_treatment: str | None  # the treatment code on the invoice; None: the pack states none
    evidence_task: bool  # a "Collect proof of export" task opens for the invoice
    gap: XFail | None = None


@dataclass(frozen=True, kw_only=True)
class PackCase:
    """One home country's exporter. Required fields describe the exporter and its trade
    partners; the optional ones default to what a country without that regime needs."""

    code: str  # the test id: test_step_NN_…[code]
    country: str
    country_name: str  # as people write it in a spreadsheet
    base_currency: str
    pack: str  # the pack the country resolves to
    fiscal_year_start_month: int
    timezone: str
    legal_name: str
    address: dict[str, str]
    registrations: tuple[Registration, ...]
    # Registrations another jurisdiction has: refused by this pack (not required here).
    foreign_registrations: tuple[Registration, ...]
    bank_account: dict[str, Any]
    port: str  # port of loading (UN/LOCODE)
    buyer_country: str
    buyer_country_name: str
    buyer_tax_id: str  # as the buyer's country writes it
    buyer_port: str
    buyer_city: str
    fx_rate: str  # 1 USD in the base currency
    open_buyer: OpenBuyer
    costing: Costing
    trade_direction: Literal["export"] = "export"
    # Customs: the pack's export declaration and the events that clear and exit it.
    declaration_type: str
    declaration: Declaration
    customs_events: tuple[CustomsEvent, ...]
    # The documents the checklist asks for that others provide or file.
    supplier_documents: tuple[ReceivedDocument, ...] = ()
    advance_filings: tuple[Filing, ...] = ()
    extra_filings: tuple[ExtraFiling, ...] = ()
    # References the checklist asks for that another party's filing returns (#132).
    received_references: tuple[ReceivedReference, ...] = ()
    # Proceeds and incentives: does the pack track realisation, and which credits are claimed.
    realisation: bool = False
    proceeds: Proceeds | None = None
    incentives: tuple[Incentive, ...] = ()
    # What the commercial invoice carries (step 10c): every case states it.
    ci_checks: CiChecks
    # Pack facts the case expects (checked against `GET /country-packs/{country}` in step 7).
    pack_facts: PackFacts = PackFacts()
    step_marks: Mapping[str, Mark] = field(default_factory=dict)
    # --- #497 export control: how step 04 classifies the product and decides its order line
    # under the seller pack's regime before confirming (None: the pack declares none).
    export_control: ExportControlCase | None = None
    # --- end #497

    def __post_init__(self) -> None:
        if not _CODE.fullmatch(self.code):
            raise ValueError(f"case code {self.code!r}: upper-case letters and digits")
        if self.realisation != (self.proceeds is not None):
            raise ValueError(f"{self.code}: a realisation regime needs its proceeds evidence")
        if self.ci_checks.evidence_task and self.ci_checks.tax_treatment is None:
            raise ValueError(f"{self.code}: an evidence task belongs to a tax treatment")
        facts = self.pack_facts
        if facts.treatment_evidence and not isinstance(facts.tax_treatment, str):
            raise ValueError(f"{self.code}: treatment evidence belongs to a tax treatment")
        handled = [d.code for d in self.supplier_documents]
        handled += [f.code for f in self.advance_filings]
        handled += [f.code for f in self.extra_filings]
        handled += [r.code for r in self.received_references]
        if len(handled) != len(set(handled)):
            raise ValueError(f"{self.code}: a checklist code is handled twice: {sorted(handled)}")
        bad = [s for s in self.step_marks if not STEP.fullmatch(s)]
        if bad:
            raise ValueError(f"{self.code}: step marks name steps as step_NN: {bad}")


def pack_fact_problems(case: PackCase, pack: Mapping[str, Any]) -> list[str]:
    """What the country pack (`GET /country-packs/{country}`) states differently from what the
    case expects (`pack_facts`): its export tax treatment and that treatment's evidence rule,
    and the languages the commercial invoice must be in. Empty when they agree (or the case
    states nothing)."""
    problems: list[str] = []
    expected = case.pack_facts
    if expected.tax_treatment is not UNCHECKED:
        exports = {
            t["code"]: t for t in pack.get("tax_treatments", []) if t["direction"] == "export"
        }
        code = expected.tax_treatment
        if code is None:
            if exports:
                problems.append(f"the pack states export tax treatments {sorted(exports)}")
        elif code not in exports:
            problems.append(f"no export tax treatment {code} in {sorted(exports)}")
        elif (exports[code].get("evidence") is not None) != expected.treatment_evidence:
            problems.append(
                f"{code}: evidence expected {expected.treatment_evidence}, the pack says"
                f" {exports[code].get('evidence')!r}"
            )
    if not isinstance(expected.ci_languages, Unchecked):
        rules = [r for r in pack.get("document_languages", []) if r["document"] == "CI"]
        stated = tuple(rules[0]["languages"]) if rules else ()
        if set(stated) != set(expected.ci_languages):
            problems.append(f"CI languages {stated}, expected {expected.ci_languages}")
    return problems


# --- #497 export control
@dataclass(frozen=True)
class ExportControlCase:
    """Step 04 under the seller pack's export-control regime: the product's classification
    (`code`, or the regime's not-listed code when `not_listed`) and the order line's decision,
    no licence required, with the catch-all answers for a not-listed product."""

    regime: str
    not_listed: bool
    code: str | None
    catch_all: Mapping[str, bool]


# --- end #497
