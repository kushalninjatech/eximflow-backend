"""`PackCase`: one home country's exporter for the 13-step acceptance test, and everything
jurisdiction-specific the shared steps read from it. The trade itself (16 t of acetone,
USD 20,000 FOB, 30% advance, 70% under a sight LC) is the same for every country.

Every field is documented in `README.md` next to this file. The rule: a step never writes a
country's literal; it reads it from the case, so a new country adds only `cases/<cc>.py`.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from tests.integration.e2e.acceptance.marks import STEP, Mark

_CODE = re.compile(r"[A-Z]{2}[A-Z0-9]*")


class Unchecked(enum.Enum):
    """A pack fact the case doesn't state (today's behaviour: the step checks nothing)."""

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
    customs_office: str
    exchange_rate: str  # the customs rate of 1 USD in the base currency
    tariff_code: str  # the line's tariff number at the country's own digits
    copy_title: str  # what the broker's copy is called (SHIPPING BILL, EAD, …)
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
            "customs_office": self.customs_office,
            "exchange_rate": self.exchange_rate,
        }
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


@dataclass(frozen=True)
class Proceeds:
    """How the country evidences export proceeds (step 11), when it tracks realisation: the
    pack's remittance and allocation fields and the certificate file its authority issues."""

    remittance: Mapping[str, str]  # extra `POST /irms` fields (purpose code, bank, branch)
    allocation: Mapping[str, str]  # extra fields on each allocation line (port code)
    certificate: Callable[[Certificate], UploadFile]  # the file `POST /ebrcs/import` reads
    certified_stage: str  # the realisation stage once the certificate is matched


@dataclass(frozen=True)
class Incentive:
    """An export incentive claimed on the declaration (step 11), in the base currency."""

    programme: str
    expected_amount: str
    facts: Mapping[str, Any]  # the declaration facts that make it eligible
    credit_ref: str  # the scrip or scroll reference when it is credited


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
    # Proceeds and incentives: does the pack track realisation, and which credits are claimed.
    realisation: bool = False
    proceeds: Proceeds | None = None
    incentives: tuple[Incentive, ...] = ()
    # Pack facts the case expects (checked against `GET /country-packs/{country}` in step 7).
    tax_treatment: str | Unchecked | None = UNCHECKED
    evidence_task: bool = False
    document_languages: tuple[str, ...] | Unchecked = UNCHECKED
    step_marks: Mapping[str, Mark] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _CODE.fullmatch(self.code):
            raise ValueError(f"case code {self.code!r}: upper-case letters and digits")
        if self.realisation != (self.proceeds is not None):
            raise ValueError(f"{self.code}: a realisation regime needs its proceeds evidence")
        if self.evidence_task and not isinstance(self.tax_treatment, str):
            raise ValueError(f"{self.code}: an evidence task belongs to a tax treatment")
        bad = [s for s in self.step_marks if not STEP.fullmatch(s)]
        if bad:
            raise ValueError(f"{self.code}: step marks name steps as step_NN: {bad}")

    @property
    def states_pack_facts(self) -> bool:
        return self.tax_treatment is not UNCHECKED or self.document_languages is not UNCHECKED


def pack_fact_problems(case: PackCase, pack: Mapping[str, Any]) -> list[str]:
    """What the country pack (`GET /country-packs/{country}`) states differently from what the
    case expects: its export tax treatment and that treatment's evidence, and the languages the
    commercial invoice must be in. Empty when they agree (or the case states nothing)."""
    problems: list[str] = []
    if case.tax_treatment is not UNCHECKED:
        exports = {
            t["code"]: t for t in pack.get("tax_treatments", []) if t["direction"] == "export"
        }
        if case.tax_treatment is None:
            if exports:
                problems.append(f"the pack states export tax treatments {sorted(exports)}")
        elif case.tax_treatment not in exports:
            problems.append(f"no export tax treatment {case.tax_treatment} in {sorted(exports)}")
        elif (exports[case.tax_treatment].get("evidence") is not None) != case.evidence_task:
            problems.append(
                f"{case.tax_treatment}: evidence expected {case.evidence_task}, the pack says"
                f" {exports[case.tax_treatment].get('evidence')!r}"
            )
    if not isinstance(case.document_languages, Unchecked):
        rules = [r for r in pack.get("document_languages", []) if r["document"] == "CI"]
        stated = tuple(rules[0]["languages"]) if rules else ()
        if set(stated) != set(case.document_languages):
            problems.append(f"CI languages {stated}, expected {case.document_languages}")
    return problems
