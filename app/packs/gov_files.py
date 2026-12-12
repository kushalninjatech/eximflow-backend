"""Government data files (ADR 0396): files a trader uploads to a government portal, drafted from
EximFlow's records, and the portal's response files read back.

A pack declares each file it knows as a `GovFileKind` (a pack fact, so it carries its sources and
whether its format has been checked on a primary source). An export kind holds a pure `build`
over plain input DTOs; a response kind holds a pure `parse` that turns the portal's file into
rows naming our record (`identifier`) and the reference the portal gave it. The core assembles
the inputs, checks completeness, stores the built file and applies references through existing
contracts; it never knows a country's format and never sends anything anywhere.

Pure data and functions: this module imports only `app.core` and `app.packs.facts`.
"""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Final

from app.packs.facts import PackFact, _code, _text, _unique

GOV_FILE_CODE_MAX: Final = 48
# A required field: a dotted path over `GovFileInput`; `[]` after a tuple field means "every item"
# (`lines[].hs_code`, `buyer.tax_ids[].value`).
_PATH: Final = re.compile(r"[a-z][a-z0-9_]*(\[\])?(\.[a-z][a-z0-9_]*(\[\])?)*")


class GovFileDirection(StrEnum):
    EXPORT_FILE = "export_file"  # EximFlow drafts it; the person uploads it on the portal
    IMPORT_RESPONSE = "import_response"  # the portal's answer, read back into the records


class GovFileRecordType(StrEnum):
    INVOICE = "invoice"
    SHIPMENT = "shipment"


class GovFileFormat(StrEnum):
    JSON = "json"
    XML = "xml"
    XLSX = "xlsx"
    CSV = "csv"


# ---------------------------------------------------------------------------------------------
# Inputs: plain values assembled from the records (packs never see ORM models)


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileAddress:
    line1: str | None = None
    line2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileTaxId:
    type: str
    value: str


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileParty:
    name: str | None
    country: str | None
    address: GovFileAddress | None = None
    tax_ids: tuple[GovFileTaxId, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileLine:
    position: int
    description: str | None
    hs_code: str | None
    quantity: Decimal | None
    unit: str | None
    unit_value: Decimal | None
    amount: Decimal | None
    currency: str | None
    # --- #640 line tax rate (ADR 0745): the seller-country indirect-tax rate, percent; None when
    # the line doesn't state one (0 = zero-rated or exempt).
    tax_rate_pct: Decimal | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileDeclaration:
    type_code: str | None
    number: str | None
    date: date | None
    customs_office: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileTransport:
    mode: str | None
    origin_country: str | None
    destination_country: str | None
    vehicle_number: str | None = None
    transporter_name: str | None = None
    # --- #639 the trip's destination: postal code, ISO 3166-2 region ("IN-GJ"), road distance.
    to_postal_code: str | None = None
    to_region: str | None = None
    distance_km: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileInput:
    """One record (an invoice or a shipment) as a pack's `build` sees it."""

    record_id: uuid.UUID
    record_type: GovFileRecordType
    ref: str | None  # our number for the record (the invoice number); the response's identifier
    issue_date: date | None
    currency: str | None
    total_amount: Decimal | None
    trade_direction: str
    tax_treatment_code: str | None
    buyer_reference: str | None
    seller: GovFileParty | None
    buyer: GovFileParty | None
    lines: tuple[GovFileLine, ...]
    declaration: GovFileDeclaration | None
    transport: GovFileTransport | None
    entity_country: str
    # --- #640 line tax rate (ADR 0745): the invoice's booked FX rate, "1 `currency` = fx_rate
    # `fx_base_currency`" (ADR 0123); None for shipments and invoices without a booked rate.
    fx_rate: Decimal | None = None
    fx_base_currency: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileInputProblem:
    """A record the file can't be built from: the required fields it lacks, or a pack's own
    cross-field finding in `message`."""

    record_id: uuid.UUID
    missing: tuple[str, ...] = ()
    message: str | None = None
    # A stable code for a problem that isn't a missing field (`lines_not_reconciled`).
    code: str | None = None


# ---------------------------------------------------------------------------------------------
# Responses


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileUpload:
    """The portal's response file. For `xlsx`/`csv` kinds the core has already read it into
    `headers` and numbered `rows` (blank cells as ""); JSON and XML kinds parse `data` themselves
    (stdlib `json`, `defusedxml`)."""

    data: bytes
    filename: str
    headers: tuple[str, ...] | None = None
    rows: tuple[tuple[int, tuple[str, ...]], ...] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileResponseRow:
    """One record the portal answered for. `identifier` is our number for it (the invoice
    number); `problem` is set when the portal refused it or the row can't be read."""

    line: int
    identifier: str | None
    reference: str | None = None
    qr: str | None = None
    acknowledged_on: date | None = None
    acknowledgement: str | None = None
    problem: str | None = None
    # --- #340: what the portal says about the document, checked by the core against the invoice
    # when given (the kind's `seller_tax_id_type` and `invoice_document_types` make them required).
    seller_tax_id: str | None = None  # the seller's tax id on the registered document
    document_date: date | None = None  # the document's own date (the invoice date)
    document_type: str | None = None  # the portal's document type code ("INV")


class GovFileFormatError(ValueError):
    """The whole file isn't this kind's response (unreadable, wrong shape, empty)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


type GovFileBuild = Callable[[tuple[GovFileInput, ...], date], bytes]
type GovFileCheck = Callable[[tuple[GovFileInput, ...]], tuple[GovFileInputProblem, ...]]
type GovFileParse = Callable[[GovFileUpload], tuple[GovFileResponseRow, ...]]


# The nested input types a required-field path may walk through.
_NESTED: Final[dict[str, type]] = {
    "seller": GovFileParty,
    "buyer": GovFileParty,
    "address": GovFileAddress,
    "tax_ids": GovFileTaxId,
    "lines": GovFileLine,
    "declaration": GovFileDeclaration,
    "transport": GovFileTransport,
}
_LISTS: Final = frozenset({"tax_ids", "lines"})


def field_path_error(path: str) -> str | None:
    """Why `path` doesn't name a field of `GovFileInput`, or None when it does."""
    if not _PATH.fullmatch(path):
        return "a required field is a dotted lower_snake path"
    current: type = GovFileInput
    for part in path.split("."):
        name, every = part.removesuffix("[]"), part.endswith("[]")
        if name not in {f.name for f in dataclasses.fields(current)}:
            return f"{current.__name__} has no field {name!r}"
        if every and name not in _LISTS:
            return f"{name!r} is not a list"
        current = _NESTED.get(name, str)
    return None


@dataclass(frozen=True, slots=True, kw_only=True)
class GovFileKind(PackFact):
    """A file a government portal takes or returns, as the pack knows it."""

    code: str  # UPPER_SNAKE, at most 48 characters, unique per pack: "IN_EINVOICE_JSON"
    name: str
    direction: GovFileDirection
    record_type: GovFileRecordType
    format: GovFileFormat
    schema_version: str
    required_fields: tuple[str, ...] = ()  # export kinds
    build: GovFileBuild | None = None  # export kinds: required
    check: GovFileCheck | None = None  # export kinds: optional cross-field rules
    parse: GovFileParse | None = None  # response kinds: required
    # Response kinds: the code of the pack's `EInvoiceScheme` whose references the file carries.
    e_invoice_scheme: str | None = None
    notes: tuple[str, ...] = ()
    # --- #340 response kinds: the registration type (`CompanyRegistration.type_code`) a row's
    # `seller_tax_id` must be one of the invoice entity's, and the `document_type` codes that mean
    # an invoice (empty: not checked).
    seller_tax_id_type: str | None = None
    invoice_document_types: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a government file kind code")
        if len(self.code) > GOV_FILE_CODE_MAX:
            raise ValueError(f"a government file kind code is at most {GOV_FILE_CODE_MAX} long")
        _text(self.name, "a government file kind name")
        _text(self.schema_version, "a schema version")
        for note in self.notes:
            _text(note, "a note")
        if self.direction is GovFileDirection.EXPORT_FILE:
            if self.build is None or self.parse is not None:
                raise ValueError("an export file kind builds the file and parses nothing")
            if self.e_invoice_scheme is not None:
                raise ValueError("only a response kind names the e-invoice scheme it records")
        else:
            if self.parse is None or self.build is not None:
                raise ValueError("a response kind parses the file and builds nothing")
            if self.required_fields or self.check is not None:
                raise ValueError("required fields and checks belong to export kinds")
            if self.e_invoice_scheme is not None:
                _code(self.e_invoice_scheme, "an e-invoice scheme code")
        _unique(self.required_fields, "required fields")
        for path in self.required_fields:
            if (error := field_path_error(path)) is not None:
                raise ValueError(f"{error}: {path!r}")
        # --- #340
        if self.direction is GovFileDirection.EXPORT_FILE and (
            self.seller_tax_id_type is not None or self.invoice_document_types
        ):
            raise ValueError("only a response kind checks the seller and document type")
        if self.seller_tax_id_type is not None:
            _code(self.seller_tax_id_type, "a registration type")
        _unique(self.invoice_document_types, "invoice document types")
        for code in self.invoice_document_types:
            _code(code, "a document type code")
