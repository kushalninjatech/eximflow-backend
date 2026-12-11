"""India: government data files (ADR 0396) for the GST e-invoice (IRN).

Sources read 2026-12-09 (official NIC / GST Council documents only):

- [S1] https://einvoice1.gst.gov.in/Documents/SampleJson.json - the IRP's answer for one
  document: `AckNo` (a JSON number, e.g. 112010000011474), `AckDt` ("2020-08-05 22:55:00"),
  `Irn` (64 lower-case hex), `SignedInvoice` and `SignedQRCode` (JWTs), `Status` ("ACT"),
  `EwbNo`/`EwbDt`/`EwbValidTill`. The decoded `SignedInvoice` payload is
  `{"data": "<the registered invoice as a JSON string>", "iss": "NIC"}`; that invoice carries
  `DocDtls.No`, our invoice number.
- [S2] https://einvoice1.gst.gov.in/Documents/UserManual_BulkE_invoiceGenerationtool.pdf (v1.01,
  pages 16-18) and https://einvoice1.gst.gov.in/Documents/EINVOICE_UserManual_Web.pdf (v1.02,
  section 6.1, figure 15): after a bulk upload the portal lists one result per request (the IRN,
  or "the appropriate error for each request") and offers "Download Excel" and
  "Download Signed JSON".
- [S3] https://einvoice1.gst.gov.in/Documents/Qrcode_procedure.pdf - `SignedQRCode` is a JWT
  whose payload `data` holds `SellerGstin`, `BuyerGstin`, `DocNo`, `DocTyp`, `DocDt`,
  `TotInvVal`, `ItemCnt`, `MainHsnCode`, `Irn`, `IrnDt`.
- [S4] https://www.gstcouncil.gov.in/sites/default/files/2024-05/notfctn-60-central-tax-english-2020.pdf
  (FORM GST INV-01, schema version 1.1) and https://einvoice1.gst.gov.in/Documents/EINVOICE_SCHEMA.xlsx
  (bulk JSON schema, attributes and validations V 1.3.1): field 1.1 IRN is "String (Length: 64)".

#340 declared the response kind only: [S4] makes each item's GST rate (`ItemList.Item.GstRt`,
INV-01 A.1.2.15 "GST_Rate", "the GST rate ... that applies to the invoiced item") mandatory for
every supply type, exports without payment included. #640 added the per-line rate, and #677
declares the upload file (`IN_EINVOICE_JSON`) in the block at the end of this module.

The signatures in the signed JSON are not checked: EximFlow records the IRN as a reference the
person obtained, it doesn't trust-verify it. Decoding the JWT payload only reads our invoice
number back.

Pure: bytes in, rows out; no database, network or clock.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from app.packs.facts import to_verify
from app.packs.gov_files import (
    GovFileDirection,
    GovFileFormat,
    GovFileFormatError,
    GovFileInput,
    GovFileInputProblem,
    GovFileKind,
    GovFileLine,
    GovFileParty,
    GovFileRecordType,
    GovFileResponseRow,
    GovFileUpload,
)
from app.validators.units import normalize_unit

SAMPLE_RESPONSE: Final = "https://einvoice1.gst.gov.in/Documents/SampleJson.json"
BULK_MANUAL: Final = (
    "https://einvoice1.gst.gov.in/Documents/UserManual_BulkE_invoiceGenerationtool.pdf"
)
WEB_MANUAL: Final = "https://einvoice1.gst.gov.in/Documents/EINVOICE_UserManual_Web.pdf"
QR_PROCEDURE: Final = "https://einvoice1.gst.gov.in/Documents/Qrcode_procedure.pdf"
INV_01: Final = (
    "https://www.gstcouncil.gov.in/sites/default/files/2024-05/"
    "notfctn-60-central-tax-english-2020.pdf"
)

# [S4] field 1.1: the IRN is 64 characters; [S1] shows lower-case hex (the IN scheme's pattern).
_IRN: Final = re.compile(r"[0-9a-fA-F]{64}")
# [S1] "AckDt": "2020-08-05 22:55:00" (IRP local time; only the date is kept).
_ACK_DT: Final = re.compile(r"(\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}")
# [S1] "Status": "ACT". Only an active IRN is recorded; a result without a status is refused.
# TODO(verify): IRP status codes in the signed JSON besides "ACT".
_ACTIVE: Final = "ACT"
# [S4] FORM GST INV-01 field 1.3 / schema `DocDtls.Typ`: INV, CRN (credit note), DBN (debit note).
INVOICE_TYPE: Final = "INV"
# [S4] / [S1] `DocDtls.Dt` and [S3] `DocDt`: "DD/MM/YYYY".
_DOC_DT: Final = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
# Guards against a hostile file: a JWT segment and a decoded payload this large aren't the IRP's.
_MAX_TOKEN: Final = 200_000
_KEYS: Final = frozenset({"Irn", "AckNo", "AckDt", "SignedInvoice", "SignedQRCode", "Status"})

NO_IRN: Final = "The IRP gave no IRN for this document."
BAD_IRN: Final = "The IRN in this result isn't 64 hexadecimal characters."
NOT_ACTIVE: Final = "The IRP reports this IRN as {status}, not active."
NO_STATUS: Final = "The result doesn't say the IRN is active."
IRN_MISMATCH: Final = "The IRN doesn't match the one in the IRP's signed invoice."
UNSIGNED: Final = "The result holds no readable signed invoice or QR code to check the IRN against."
REFUSED: Final = "The IRP didn't register this document: {detail}"


def _jwt_payload(token: object) -> dict[str, object] | None:
    """The decoded middle part of a JWT, or None when it isn't one. No signature check: see the
    module docstring."""
    if not isinstance(token, str) or len(token) > _MAX_TOKEN:
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    body = parts[1]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        payload = json.loads(raw, parse_float=Decimal)
    except (binascii.Error, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _data(token: object) -> dict[str, object] | None:
    """The `data` object inside a signed JWT's payload ([S1], [S3]: a JSON string)."""
    payload = _jwt_payload(token)
    raw = payload.get("data") if payload is not None else None
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or len(raw) > _MAX_TOKEN:
        return None
    try:
        data = json.loads(raw, parse_float=Decimal)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _text(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | str | Decimal):
        text = str(value).strip()
        return text or None
    return None


@dataclass(frozen=True, slots=True)
class _Signed:
    """What the signed invoice ([S1]) or, failing that, the signed QR code ([S3]) says."""

    irn: str | None
    number: str | None
    seller: str | None
    doc_type: str | None
    doc_date: date | None


def _doc_date(value: object) -> date | None:
    match = _DOC_DT.fullmatch(_text(value) or "")
    if match is None:
        return None
    day, month, year = (int(g) for g in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _signed(result: dict[str, object]) -> _Signed | None:
    """The document as the IRP signed it: `Irn`, `DocDtls.No/Typ/Dt` and `SellerDtls.Gstin` of the
    signed invoice ([S1]), else `Irn`, `DocNo`, `DocTyp`, `DocDt`, `SellerGstin` of the signed QR
    code ([S3]). None when neither can be read."""
    invoice = _data(result.get("SignedInvoice"))
    if invoice is not None:
        details = invoice.get("DocDtls")
        seller = invoice.get("SellerDtls")
        doc = details if isinstance(details, dict) else {}
        return _Signed(
            irn=_text(invoice.get("Irn")),
            number=_text(doc.get("No")),
            seller=_text(seller.get("Gstin")) if isinstance(seller, dict) else None,
            doc_type=_text(doc.get("Typ")),
            doc_date=_doc_date(doc.get("Dt")),
        )
    qr = _data(result.get("SignedQRCode"))
    if qr is None:
        return None
    return _Signed(
        irn=_text(qr.get("Irn")),
        number=_text(qr.get("DocNo")),
        seller=_text(qr.get("SellerGstin")),
        doc_type=_text(qr.get("DocTyp")),
        doc_date=_doc_date(qr.get("DocDt")),
    )


def _ack_date(value: object) -> date | None:
    text = _text(value)
    if text is None:
        return None
    match = _ACK_DT.fullmatch(text)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _refusal(result: dict[str, object]) -> str | None:
    """The IRP's error text for a refused request.

    TODO(verify): the error shape of a refused request in the bulk download. [S2] says an error
    is shown per request but doesn't print it; `ErrorDetails[].ErrorMessage` (the API's shape)
    and `ErrorMessage` are read when present."""
    messages: list[str] = []
    details = result.get("ErrorDetails")
    if isinstance(details, list):
        for item in details:
            if isinstance(item, dict) and (text := _text(item.get("ErrorMessage"))):
                messages.append(text)
    if (text := _text(result.get("ErrorMessage"))) is not None:
        messages.append(text)
    return "; ".join(messages)[:400] if messages else None


def _row(line: int, result: dict[str, object]) -> GovFileResponseRow:
    signed = _signed(result)
    # IRNs are hexadecimal; stored lower-case as the IRP issues them ([S1]).
    reference = (_text(result.get("Irn")) or "").lower() or None
    status = _text(result.get("Status"))
    problem: str | None = None
    if reference is None:
        refusal = _refusal(result)
        problem = REFUSED.format(detail=refusal) if refusal else NO_IRN
    elif not _IRN.fullmatch(reference):
        problem = BAD_IRN
    elif status is None:
        problem = NO_STATUS
    elif status.upper() != _ACTIVE:
        problem = NOT_ACTIVE.format(status=status)
    elif signed is None:
        problem = UNSIGNED
    elif (signed.irn or "").lower() != reference:
        # The outer IRN must be the one the IRP signed: never trust an edited file's outer field.
        problem = IRN_MISMATCH
    return GovFileResponseRow(
        line=line,
        identifier=signed.number if signed is not None else None,
        reference=reference if problem is None else None,
        qr=_text(result.get("SignedQRCode")) if problem is None else None,
        acknowledged_on=_ack_date(result.get("AckDt")),
        acknowledgement=_text(result.get("AckNo")),
        problem=problem,
        seller_tax_id=signed.seller if signed is not None else None,
        document_date=signed.doc_date if signed is not None else None,
        document_type=signed.doc_type if signed is not None else None,
    )


def parse_einvoice_response(upload: GovFileUpload) -> tuple[GovFileResponseRow, ...]:
    """The IRP's signed JSON: one result object per document ([S1]), or a list of them.

    TODO(verify): the wrapper of the bulk "Download Signed JSON" file. [S2] names the download
    but only the single-document shape ([S1]) is published; a list of those objects is read, as
    is one object on its own."""
    try:
        parsed = json.loads(upload.data.decode("utf-8-sig"), parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as err:
        raise GovFileFormatError("unreadable", "The file isn't JSON.") from err
    results = [parsed] if isinstance(parsed, dict) else parsed
    if not isinstance(results, list):
        raise GovFileFormatError("wrong_shape", "The file isn't the IRP's signed JSON.")
    if not results:
        raise GovFileFormatError("empty", "The file holds no results.")
    if not all(isinstance(r, dict) and _KEYS & r.keys() for r in results):
        raise GovFileFormatError("wrong_shape", "The file isn't the IRP's signed JSON.")
    return tuple(_row(n, r) for n, r in enumerate(results, start=1))


EINVOICE_RESPONSE: Final = GovFileKind(
    code="IN_EINVOICE_RESPONSE",
    name="E-invoice response (IRP)",
    direction=GovFileDirection.IMPORT_RESPONSE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.JSON,
    schema_version="1.1",  # [S4] FORM GST INV-01 "Schema (Version 1.1)"
    parse=parse_einvoice_response,
    e_invoice_scheme="IRN",
    # The core checks each row against the invoice: the seller's GSTIN, an INV document ([S4]).
    seller_tax_id_type="GSTIN",
    invoice_document_types=(INVOICE_TYPE,),
    notes=(
        "Upload the signed JSON downloaded after a bulk upload on the e-invoice portal; each "
        "registered invoice gets its IRN and signed QR code.",
    ),
    provenance=to_verify(
        SAMPLE_RESPONSE,
        BULK_MANUAL,
        WEB_MANUAL,
        QR_PROCEDURE,
        INV_01,
        what=(
            "Only the single-document answer is published (SampleJson.json); confirm the shape "
            "of the bulk 'Download Signed JSON' file, how a refused request appears in it, and "
            "the status codes besides ACT."
        ),
    ),
)


# --- #677 IRP upload file
# The IRP bulk-upload JSON (`IN_EINVOICE_JSON`): one document per export invoice, or per supply
# to an SEZ unit, drafted for the person to upload on the e-invoice portal. EximFlow never files.
#
# Sources read 2026-12-11 (official NIC / GSTN pages and files only):
#
# - [S4] https://einvoice1.gst.gov.in/Documents/EINVOICE_SCHEMA.xlsx (V 1.3.1): sheet "Schema"
#   ("E-Invoice Bulk JSON Schema": fields, types, lengths, patterns, required lists), sheet
#   "Validations" (items 6, 15-17, 25; items 2, 4-6, 9-10 on items; "Calculation of Values"),
#   sheet "Sample JSON" (the bulk file is a JSON array of documents, `Version` "1.1") and sheet
#   "E-Invoice Attributes" (number widths: Qty Number(10,3), UnitPrice Number(12,3), amounts
#   Number(12,2), totals Number(14,2), GstRt Number(3,3)).
# - [S5] https://einv-apisandbox.nic.in/version1.03/generate-irn.html: the JSON schema with
#   patterns (saved as tests/fixtures/in_einvoice/irp-schema-v1.03.json) and the validations list:
#   "In case of transaction of direct export, recipient GSTIN has to be URP and state code has to
#   be 96, PIN code should be 999999, POS should be 96"; "First two digits of the Supplier /
#   Recipient GSTIN should match with the state code ... except if supply type is exports wherein
#   Recipient state code will be 96"; "In case of Exports and SEZ, the supply is always
#   Interstate"; "In case of export transaction, IGST tax rate and value has to be passed"; "In
#   case of EXPWOP and SEZWOP, Passed IGST Value of Item will not be validated even if actual tax
#   rate is passed, if the passed value of IGST for that is ZERO"; "Tax rate 0.5% is withdrawn";
#   "Only the allowed tax rates will be accepted"; the rupee tolerance on calculated values.
# - [S6] https://einvoice1.gst.gov.in/Others/MasterCodes: the UQC list ("UQC Codes"). Its
#   "Tax Rates" list sits behind a captcha and wasn't read.
# - [S7] https://einvoice1.gst.gov.in/Documents/UserManual_BulkE_invoiceGenerationtool.pdf
#   (pp.5-8): one JSON file carries many invoices, at most 2 MB, conforming to the schema.
#
# Pure: inputs in, bytes out; no database, network or clock. Every number is a `Decimal` written
# as a JSON number by `_dump`; no `float` is ever made.

API_SCHEMA: Final = "https://einv-apisandbox.nic.in/version1.03/generate-irn.html"
SCHEMA_XLSX: Final = "https://einvoice1.gst.gov.in/Documents/EINVOICE_SCHEMA.xlsx"
MASTER_CODES: Final = "https://einvoice1.gst.gov.in/Others/MasterCodes"

# The IN pack's export treatments (facts.py `EXPORT_LUT`, `EXPORT_IGST_PAID`).
_LUT: Final = "EXPORT_LUT"
_IGST_PAID: Final = "EXPORT_IGST_PAID"
_INR: Final = "INR"
_IN: Final = "IN"
# [S4]/[S5] `TranDtls.SupTyp` enum: EXPWP, EXPWOP, SEZWP, SEZWOP ("SEZ with/without payment",
# "Export with/without payment"). Key: (IGST paid, buyer in India).
# TODO(verify): [S5] says "SEZWP is bifurcated into SEZWPA and SEZWPNA" while its enum keeps SEZWP.
_SUPPLY_TYPES: Final[dict[tuple[bool, bool], str]] = {
    (False, False): "EXPWOP",
    (True, False): "EXPWP",
    (False, True): "SEZWOP",
    (True, True): "SEZWP",
}
_EXPORTS: Final = frozenset({"EXPWOP", "EXPWP"})
_WITH_IGST: Final = frozenset({"EXPWP", "SEZWP"})
# [S4] "Validations" item 15 and [S5]: a direct export's buyer is "URP" with state code and POS
# 96 ([S4] State master: 96 "OTHER COUNTRIES"); [S5]: "PIN code should be 999999".
_URP: Final = "URP"
_ABROAD: Final = "96"
_EXPORT_PIN: Final = 999999
# [S4]/[S5] `SellerDtls.Gstin`: "([0-9]{2}[0-9A-Z]{13})"; the first two digits are the state code
# ([S5] "First two digits of the Supplier / Recipient GSTIN should match with the state code").
_GSTIN: Final = re.compile(r"[0-9]{2}[0-9A-Z]{13}")
# [S4] `DocDtls.No`: "^([A-Z1-9]{1}[A-Z0-9/-]{0,15})$"; "Validations" item 6: not starting with
# 0, / or -, no lower-case letters.
_DOC_NO: Final = re.compile(r"[A-Z1-9][A-Z0-9/-]{0,15}")
# [S5] `ItemList.HsnCd`: "^(?!0+$)([0-9]{4}|[0-9]{6}|[0-9]{8})$" ([S4] items 2: 4, 6 or 8 digits).
_HSN: Final = re.compile(r"(?!0+$)(?:[0-9]{4}|[0-9]{6}|[0-9]{8})")
# [S4]/[S5] `Pin`: number, 100000-999999.
_PIN: Final = re.compile(r"[1-9][0-9]{5}")
# [S5] `ExpDtls.Port`: "^[0-9|A-Z|a-z]{2,10}$"; `ShipBNo` at most 20 characters.
_PORT: Final = re.compile(r"[0-9A-Za-z]{2,10}")
_SHIP_BILL_MAX: Final = 20
# [S5] names and addresses: "^([^\"])*$" (no double quote); minimum length 3 ([S4]).
_TEXT_MIN: Final = 3
# [S4] "E-Invoice Attributes": GstRt Number(3,3) and [S5] maximum 999.999.
_RATE_MAX: Final = Decimal("999.999")
# [S5] "Tax rate 0.5% is withdrawn".
# TODO(verify): the IRP's full list of allowed GST rates (MasterCodes "Tax Rates", captcha-gated).
_WITHDRAWN_RATES: Final = frozenset({Decimal("0.5")})
# [S4] number widths: amounts 2 decimals, Qty and UnitPrice 3.
_CENTS: Final = Decimal("0.01")
_MILLS: Final = Decimal("0.001")
_ZERO: Final = Decimal(0)

# Rec 20 code (app/validators/units.py) -> UQC ([S6] "UQC Codes", read 2026-12-11), only where
# the UQC's description names the same unit; nothing falls back to OTH. Reused by #639.
# TODO(verify): TNE maps to TON "TONNES"; [S6] also lists MTS "METRIC TON" for the same unit.
REC20_TO_UQC: Final[dict[str, str]] = {
    "KGM": "KGS",  # KILOGRAMS
    "GRM": "GMS",  # GRAMMES
    "TNE": "TON",  # TONNES
    "MTQ": "CBM",  # CUBIC METERS
    "LTR": "LTR",  # LITRES
    "MLT": "MLT",  # MILILITRE
    "MTR": "MTR",  # METERS
    "CMT": "CMS",  # CENTIMETERS
    "KMT": "KME",  # KILOMETRE
    "YRD": "YDS",  # YARDS
    "GLL": "UGS",  # US GALLONS
    "H87": "PCS",  # PIECES
    "C62": "UNT",  # UNITS
    "PR": "PRS",  # PAIRS
    "DZN": "DOZ",  # DOZENS
    "GRO": "GRS",  # GROSS
}

NO_RATE: Final = "Line {position} has no GST rate. Add it on the shipment or order line."
RATE_NOT_ALLOWED: Final = "The GST rate {rate}% on line {position} isn't one the IRP accepts."
NOT_EXPORT: Final = (
    "Set the invoice's tax treatment to an export treatment before drafting the e-invoice."
)
NO_INR_RATE: Final = "Book an INR exchange rate on the invoice before drafting the e-invoice."
NO_UQC: Final = "The unit {unit} on line {position} has no GST unit code (UQC)."
NO_SELLER_GSTIN: Final = "The seller has no GSTIN."
NO_SEZ_GSTIN: Final = "The SEZ unit has no GSTIN. Add it to the buyer's tax ids."
BAD_DOC_NO: Final = "The invoice number {ref} doesn't meet the IRP's document number rules."
# Beyond the ticket's list: schema rules a file can't be valid without ([S4], [S5]).
BAD_HSN: Final = "The HS code {code} on line {position} isn't the 4, 6 or 8 digits the IRP takes."
BAD_SELLER_PIN: Final = "The seller's PIN code {pin} isn't the 6 digits the IRP takes."
# [S5] ItemList Qty, UnitPrice, TotAmt, AssAmt: "minimum": 0.
NEGATIVE: Final = (
    "Line {position} has a negative amount, quantity or price. The IRP takes none below 0."
)
TOO_SHORT: Final = 'The {what} "{value}" is shorter than the 3 characters the IRP takes.'


def _gstin(party: GovFileParty | None) -> str | None:
    """The party's GSTIN (a `tax_ids` entry of type GSTIN), when it has the IRP's shape."""
    if party is None:
        return None
    for tax_id in party.tax_ids:
        value = tax_id.value.strip().upper()
        if tax_id.type.strip().upper() == "GSTIN" and _GSTIN.fullmatch(value):
            return value
    return None


def _supply_type(inp: GovFileInput) -> str | None:
    """Decision 1: the export treatment says with or without IGST; a buyer in India under an
    export treatment is an SEZ supply (facts.py: both treatments cover SEZ supplies)."""
    treatment = (inp.tax_treatment_code or "").strip().upper()
    if treatment not in (_LUT, _IGST_PAID):
        return None
    in_india = _buyer_country(inp) == _IN
    return _SUPPLY_TYPES[(treatment == _IGST_PAID, in_india)]


def _buyer_country(inp: GovFileInput) -> str:
    return ((inp.buyer.country if inp.buyer else None) or "").strip().upper()


def _currency(inp: GovFileInput) -> str:
    return (inp.currency or "").strip().upper()


def _fx(inp: GovFileInput) -> Decimal | None:
    """Rupees per unit of the invoice currency: 1 for INR, else the booked rate when its base is
    INR (decision 4; [S4] `TotInvVal`/`AssAmt` are rupee values).
    TODO(verify): the rate GST valuation needs for a foreign-currency invoice (CGST Rules r.34)."""
    if _currency(inp) == _INR:
        return Decimal(1)
    if inp.fx_rate is None or (inp.fx_base_currency or "").strip().upper() != _INR:
        return None
    return inp.fx_rate


def _uqc(unit: str | None) -> str | None:
    if not unit:
        return None
    found = normalize_unit(unit)
    return REC20_TO_UQC.get(found.value) if found.ok and found.value is not None else None


def _hsn(code: str | None) -> str:
    return re.sub(r"[^0-9]", "", code or "")


def _pin(postal_code: str | None) -> str:
    return re.sub(r"\s", "", postal_code or "")


def _rate_allowed(rate: Decimal) -> bool:
    """[S4]/[S5]: 0 to 999.999 with at most 3 decimals, and not a withdrawn rate."""
    if rate < 0 or rate > _RATE_MAX or rate != rate.quantize(_MILLS):
        return False
    return rate.normalize() not in _WITHDRAWN_RATES


def _short_text(inp: GovFileInput) -> tuple[str, str] | None:
    """The first name or address text below the schema's 3-character minimum."""
    seller, buyer = inp.seller, inp.buyer
    fields = (
        ("seller's name", seller.name if seller else None),
        ("seller's address", seller.address.line1 if seller and seller.address else None),
        ("seller's city", seller.address.city if seller and seller.address else None),
        ("buyer's name", buyer.name if buyer else None),
        ("buyer's address", buyer.address.line1 if buyer and buyer.address else None),
        ("buyer's city", buyer.address.city if buyer and buyer.address else None),
    )
    for what, value in fields:
        text = (value or "").strip()
        if len(text) < _TEXT_MIN:
            return what, text
    return None


def _line_problem(line: GovFileLine) -> str | None:
    if any(v is not None and v < 0 for v in (line.amount, line.quantity, line.unit_value)):
        return NEGATIVE.format(position=line.position)
    if line.tax_rate_pct is None:
        return NO_RATE.format(position=line.position)
    if not _rate_allowed(line.tax_rate_pct):
        return RATE_NOT_ALLOWED.format(rate=_num(line.tax_rate_pct), position=line.position)
    if _uqc(line.unit) is None:
        return NO_UQC.format(unit=line.unit or "", position=line.position)
    if not _HSN.fullmatch(_hsn(line.hs_code)):
        return BAD_HSN.format(code=line.hs_code or "", position=line.position)
    return None


def _problem(inp: GovFileInput) -> str | None:
    supply = _supply_type(inp)
    if supply is None:
        return NOT_EXPORT
    if _gstin(inp.seller) is None:
        return NO_SELLER_GSTIN
    if supply not in _EXPORTS and _gstin(inp.buyer) is None:
        return NO_SEZ_GSTIN
    if _fx(inp) is None:
        return NO_INR_RATE
    if not _DOC_NO.fullmatch(inp.ref or ""):
        return BAD_DOC_NO.format(ref=inp.ref or "")
    pin = _pin(inp.seller.address.postal_code if inp.seller and inp.seller.address else None)
    if not _PIN.fullmatch(pin):
        return BAD_SELLER_PIN.format(pin=pin)
    if (short := _short_text(inp)) is not None:
        return TOO_SHORT.format(what=short[0], value=short[1])
    for line in inp.lines:
        if (found := _line_problem(line)) is not None:
            return found
    return None


def check_einvoice(inputs: tuple[GovFileInput, ...]) -> tuple[GovFileInputProblem, ...]:
    """One problem per record that can't become a valid IRP document (the first found)."""
    out: list[GovFileInputProblem] = []
    for inp in inputs:
        if (message := _problem(inp)) is not None:
            out.append(GovFileInputProblem(record_id=inp.record_id, message=message))
    return tuple(out)


# ---------------------------------------------------------------------------------------------
# Writing: an ordered tree of str / int / Decimal, dumped without floats


type _Value = str | int | Decimal | dict[str, _Value] | list[_Value]


def _round(value: Decimal, places: Decimal) -> Decimal:
    """[S4] widths; ROUND_HALF_UP.
    TODO(verify): the IRP's rounding rule; [S5] only gives a rupee tolerance on calculated values."""
    return value.quantize(places, rounding=ROUND_HALF_UP)


def _num(value: Decimal) -> str:
    """A JSON number with no exponent and no trailing zeros ("1036080", "12450.5")."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _dump(value: _Value) -> str:
    if isinstance(value, dict):
        return "{" + ",".join(f"{_dump(k)}:{_dump(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_dump(v) for v in value) + "]"
    if isinstance(value, Decimal):
        return _num(value)
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _text_field(value: str | None, limit: int) -> str:
    """[S5] names and addresses take no double quote; cut to the schema's maximum length."""
    return (value or "").replace('"', "'").strip()[:limit]


def _put_text(block: dict[str, _Value], key: str, value: str | None, limit: int) -> None:
    """An optional text field, written only when it meets the 3-character minimum ([S4])."""
    text = _text_field(value, limit)
    if len(text) >= _TEXT_MIN:
        block[key] = text


def _dmy(day: date) -> str:
    return f"{day:%d/%m/%Y}"  # [S4] "DD/MM/YYYY"


def _seller(inp: GovFileInput) -> dict[str, _Value]:
    """[S4] `SellerDtls` in schema order; required Gstin, LglNm, Addr1, Loc, Pin, Stcd."""
    seller = inp.seller
    assert seller is not None
    assert seller.address is not None
    gstin = _gstin(seller)
    assert gstin is not None  # checked
    address = seller.address
    block: dict[str, _Value] = {
        "Gstin": gstin,
        "LglNm": _text_field(seller.name, 100),
        "Addr1": _text_field(address.line1, 100),
    }
    _put_text(block, "Addr2", address.line2, 100)
    block["Loc"] = _text_field(address.city, 50)
    block["Pin"] = int(_pin(address.postal_code))
    block["Stcd"] = gstin[:2]  # [S5] the state code is the GSTIN's first two digits
    return block


def _buyer(inp: GovFileInput, supply: str) -> dict[str, _Value]:
    """[S4] `BuyerDtls` in schema order; required Gstin, LglNm, Pos, Addr1, Loc, Stcd.

    Export: Gstin URP, Pos and Stcd 96, Pin 999999 ([S4] item 15, [S5]). SEZ unit: its GSTIN,
    Stcd its first two digits ([S5]: only exports are exempt from the match), Pos the same.
    TODO(verify): Pos and Stcd for an SEZ buyer; [S4] "Validations" item 16 says both are 96."""
    buyer = inp.buyer
    assert buyer is not None
    assert buyer.address is not None
    address = buyer.address
    if supply in _EXPORTS:
        gstin, state = _URP, _ABROAD
        pin: int | None = _EXPORT_PIN
    else:
        found = _gstin(buyer)
        assert found is not None  # checked
        gstin, state = found, found[:2]
        own = _pin(address.postal_code)
        pin = int(own) if _PIN.fullmatch(own) else None  # optional for a buyer ([S4])
    block: dict[str, _Value] = {
        "Gstin": gstin,
        "LglNm": _text_field(buyer.name, 100),
        "Pos": state,
        "Addr1": _text_field(address.line1, 100),
    }
    _put_text(block, "Addr2", address.line2, 100)
    block["Loc"] = _text_field(address.city, 100)
    if pin is not None:
        block["Pin"] = pin
    block["Stcd"] = state
    return block


@dataclass(frozen=True, slots=True)
class _Item:
    block: dict[str, _Value]
    assessable: Decimal
    igst: Decimal
    total: Decimal
    foreign: Decimal


def _item(n: int, line: GovFileLine, fx: Decimal, supply: str) -> _Item:
    """[S4] `ItemList.Item` in schema order. Assessable value in rupees = line amount x rate
    (decision 2); no discount, so TotAmt = AssAmt ([S4] "Taxable Value = Gross Amount -
    Discount"). IGST = AssAmt x GstRt / 100 with payment, 0 without ([S5]: EXPWOP/SEZWOP pass the
    real rate with IGST 0); CGST/SGST 0 ([S5] exports and SEZ are always inter-State).
    TotItemVal = AssAmt + IgstAmt ([S4] "Total Value of Item").
    TODO(verify): IsServc is "N" on every line; EximFlow holds no goods/service flag on a line."""
    assert line.tax_rate_pct is not None
    assert line.amount is not None
    assert line.quantity is not None
    assert line.unit_value is not None
    uqc = _uqc(line.unit)
    assert uqc is not None  # checked
    rate = line.tax_rate_pct
    assessable = _round(line.amount * fx, _CENTS)
    igst = _round(assessable * rate / 100, _CENTS) if supply in _WITH_IGST else _ZERO
    total = assessable + igst
    block: dict[str, _Value] = {"SlNo": str(n)}  # [S5] SlNo "^([0-9]{1,6})$"
    _put_text(block, "PrdDesc", line.description, 300)
    block.update(
        {
            "IsServc": "N",
            "HsnCd": _hsn(line.hs_code),
            "Qty": _round(line.quantity, _MILLS),
            "Unit": uqc,
            "UnitPrice": _round(line.unit_value * fx, _MILLS),
            "TotAmt": assessable,
            "AssAmt": assessable,
            "GstRt": rate.normalize(),
            "IgstAmt": igst,
            "CgstAmt": _ZERO,
            "SgstAmt": _ZERO,
            "TotItemVal": total,
        }
    )
    return _Item(block, assessable, igst, total, _round(line.amount, _CENTS))


def _export_details(inp: GovFileInput) -> dict[str, _Value]:
    """[S4] `ExpDtls` (all optional), in schema order, for exports only (decision 6): the
    shipping bill number and date and the port when the shipment's declaration has them (an
    e-invoice is usually drafted before the shipping bill), the invoice currency when it isn't
    INR, and the buyer's country."""
    block: dict[str, _Value] = {}
    declaration = inp.declaration
    if declaration is not None:
        number = _text_field(declaration.number, _SHIP_BILL_MAX + 1)
        if number and len(number) <= _SHIP_BILL_MAX:
            block["ShipBNo"] = number
        if declaration.date is not None:
            block["ShipBDt"] = _dmy(declaration.date)
        port = (declaration.customs_office or "").strip().upper()
        if _PORT.fullmatch(port):
            block["Port"] = port
    if _currency(inp) != _INR:
        block["ForCur"] = _currency(inp)
    country = _buyer_country(inp)
    if re.fullmatch(r"[A-Z]{2}", country):
        block["CntCode"] = country
    return block


def _document(inp: GovFileInput) -> dict[str, _Value]:
    supply = _supply_type(inp)
    fx = _fx(inp)
    assert supply is not None
    assert fx is not None
    assert inp.issue_date is not None
    items = [_item(n, line, fx, supply) for n, line in enumerate(inp.lines, start=1)]
    values: dict[str, _Value] = {
        "AssVal": sum((i.assessable for i in items), _ZERO),
        "CgstVal": _ZERO,
        "SgstVal": _ZERO,
        "IgstVal": sum((i.igst for i in items), _ZERO),
        "TotInvVal": sum((i.total for i in items), _ZERO),
    }
    if _currency(inp) != _INR:
        # [S4] "Final Invoice Value in Additional Currency": the lines in the invoice currency.
        # TODO(verify): whether TotInvValFc includes the IGST of an EXPWP or SEZWP invoice.
        values["TotInvValFc"] = sum((i.foreign for i in items), _ZERO)
    document: dict[str, _Value] = {
        "Version": EINVOICE_JSON_VERSION,
        "TranDtls": {"TaxSch": "GST", "SupTyp": supply},
        "DocDtls": {"Typ": INVOICE_TYPE, "No": inp.ref or "", "Dt": _dmy(inp.issue_date)},
        "SellerDtls": _seller(inp),
        "BuyerDtls": _buyer(inp, supply),
        "ItemList": [i.block for i in items],
        "ValDtls": values,
    }
    if supply in _EXPORTS:
        document["ExpDtls"] = _export_details(inp)
    return document


def build_einvoice(inputs: tuple[GovFileInput, ...], on: date) -> bytes:
    """The bulk-upload file: a JSON array of documents in input order ([S4] "Sample JSON", [S7]).
    `on` isn't written: the document date is the invoice's own."""
    del on
    return _dump([_document(inp) for inp in inputs]).encode("utf-8")


EINVOICE_JSON_VERSION: Final = "1.1"  # [S4] "Sample JSON" and [S5] sample: "Version": "1.1"

EINVOICE_JSON: Final = GovFileKind(
    code="IN_EINVOICE_JSON",
    name="E-invoice upload file (IRP)",
    direction=GovFileDirection.EXPORT_FILE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.JSON,
    schema_version=EINVOICE_JSON_VERSION,
    required_fields=(
        "issue_date",
        "tax_treatment_code",
        "seller.tax_ids",
        "seller.address.line1",
        "seller.address.postal_code",
        "buyer.name",
        "buyer.country",
        "lines",
        "lines[].hs_code",
        "lines[].quantity",
        "lines[].unit",
        "lines[].unit_value",
        "lines[].amount",
        "lines[].tax_rate_pct",
        # [S4] SellerDtls LglNm and Loc, BuyerDtls Addr1 and Loc are mandatory.
        "seller.name",
        "seller.address.city",
        "buyer.address.line1",
        "buyer.address.city",
    ),
    build=build_einvoice,
    check=check_einvoice,
    notes=(
        "Upload this file on the e-invoice portal (Bulk Generation); then read the signed JSON "
        "back with the e-invoice response file to record each IRN.",
    ),
    provenance=to_verify(
        SCHEMA_XLSX,
        API_SCHEMA,
        MASTER_CODES,
        BULK_MANUAL,
        INV_01,
        what=(
            "Confirm the IRP's allowed GST rates, the rounding rule, the SEZ buyer's POS and state "
            "code, SEZWP against SEZWPA/SEZWPNA, TotInvValFc for IGST-paid exports, the rupee "
            "rate GST valuation needs, and the Rec 20 to UQC table (TNE as TON)."
        ),
    ),
)

# --- #639 e-way bill
# The e-way bill bulk-generation JSON (`IN_EWAYBILL_JSON`): one e-way bill (FORM GST EWB-01) per
# export invoice for the road trip from the seller to the port of exit, drafted for the person to
# upload on the e-way bill portal (Bulk Generation). EximFlow never files; the person records the
# EWB number and validity on the trip's permit fields.
#
# Sources read 2026-12-12 (official NIC / GST pages and files only):
#
# - [E1] https://docs.ewaybillgst.gov.in/Documents/bulkewb/EWB_Attributes_new.xlsx, linked from
#   https://docs.ewaybillgst.gov.in/html/formatdownloadnew.html ("E-Waybill Attributes, JSON
#   Schema & Sample JSON File, Updated 17/06/2021"): sheet "EWB Attributes" ("EWB JSON ATTRIBUTES
#   - Version (1.0.0621)": types, widths, mandatory; its "Validations on Columns" column sits one
#   row below its attribute from `subSupplyDesc` on), sheet "Schema" (saved as
#   tests/fixtures/in_ewaybill/ewb-bulk-schema.json), sheet "Validations" (items 1-32, Table 2
#   supply/document types: Outward - Export - Tax Invoice - From Self - To URP), sheet "Master
#   Codes" (Supply Type O, Sub Type Export 3, Doc Type INV, Trans Mode Road 1, Units, States,
#   Vehicle Type R, Transaction Type Regular 1).
# - [E2] https://docs.ewaybillgst.gov.in/apidocs/version1.03/generate-eway-bill.html: the API's
#   validations ("If the distance is passed as '0' (Zero) ... the system will replace the distance
#   as per the database"; "For 'Other Country', State code as 96 as well as 99 are accepted but
#   system stores the state code as 99"; "In case of import or export, the actual distance being
#   travelled in the country has to be passed"; the e-invoice block quoted at `EWB_EINVOICE`).
# - [E3] https://docs.ewaybillgst.gov.in/apidocs/state-code.html: the state code list.
# - [E4] https://docs.ewaybillgst.gov.in/apidocs/master-codes-list.html: master codes and "Valid
#   Formats of Vehicle Numbers".
# - [E5] https://docs.ewaybillgst.gov.in/Documents/usermanual_ewb.pdf (v1.7, 24/06/2025) pp.27-32:
#   Export uses a Tax Invoice to GSTIN URP; the four transaction types; the document number takes
#   letters, digits, / and - only; the portal computes the PIN-to-PIN distance and allows +/-10%.
# - [E6] https://docs.ewaybillgst.gov.in/Documents/GST_EWB_01.pdf: FORM GST EWB-01 (rule 138),
#   note 3 "Place of Delivery shall indicate the PIN Code of place of delivery".
#
# Pure: inputs in, bytes out; no database, network or clock. Numbers are `Decimal` or `int`,
# written by `_dump` (no `float`).

EWB_ATTRIBUTES: Final = "https://docs.ewaybillgst.gov.in/Documents/bulkewb/EWB_Attributes_new.xlsx"
EWB_API: Final = "https://docs.ewaybillgst.gov.in/apidocs/version1.03/generate-eway-bill.html"
EWB_STATE_CODES: Final = "https://docs.ewaybillgst.gov.in/apidocs/state-code.html"
EWB_MASTER_CODES: Final = "https://docs.ewaybillgst.gov.in/apidocs/master-codes-list.html"
EWB_USER_MANUAL: Final = "https://docs.ewaybillgst.gov.in/Documents/usermanual_ewb.pdf"
EWB_01: Final = "https://docs.ewaybillgst.gov.in/Documents/GST_EWB_01.pdf"

# [E1] "EWB JSON ATTRIBUTES - Version (1.0.0621)".
# TODO(verify): the bulk file's version string; [E1] Sample JSON says 1.0.1118 and EWB_JSON.json 1.0.0501.
EWAYBILL_JSON_VERSION: Final = "1.0.0621"

# ISO 3166-2:IN subdivision -> GST state code ([E3], [E1] "Master Codes" States). Superseded ISO
# codes still name the same state, so both are taken (Odisha OR/OD, Chhattisgarh CT/CG, Uttarakhand
# UT/UK, Telangana TG/TS, Dadra and Nagar Haveli and Daman and Diu DN/DD/DH).
# TODO(verify): the ISO 3166-2:IN codes against the ISO Online Browsing Platform (only cross-checked
# against the `holidays` package's subdivision list, which follows ISO 3166-2).
ISO_3166_2_TO_GST_STATE: Final[dict[str, str]] = {
    "IN-JK": "1",  # JAMMU AND KASHMIR
    "IN-HP": "2",  # HIMACHAL PRADESH
    "IN-PB": "3",  # PUNJAB
    "IN-CH": "4",  # CHANDIGARH
    "IN-UK": "5",  # UTTARAKHAND
    "IN-UT": "5",
    "IN-HR": "6",  # HARYANA
    "IN-DL": "7",  # DELHI
    "IN-RJ": "8",  # RAJASTHAN
    "IN-UP": "9",  # UTTAR PRADESH
    "IN-BR": "10",  # BIHAR
    "IN-SK": "11",  # SIKKIM
    "IN-AR": "12",  # ARUNACHAL PRADESH
    "IN-NL": "13",  # NAGALAND
    "IN-MN": "14",  # MANIPUR
    "IN-MZ": "15",  # MIZORAM
    "IN-TR": "16",  # TRIPURA
    "IN-ML": "17",  # MEGHALAYA
    "IN-AS": "18",  # ASSAM
    "IN-WB": "19",  # WEST BENGAL
    "IN-JH": "20",  # JHARKHAND
    "IN-OD": "21",  # ORISSA ([E3]; Odisha)
    "IN-OR": "21",
    "IN-CG": "22",  # CHHATTISGARH
    "IN-CT": "22",
    "IN-MP": "23",  # MADHYA PRADESH
    "IN-GJ": "24",  # GUJARAT
    "IN-DH": "26",  # DADRA AND NAGAR HAVELI & DAMAN AND DIU ([E3]: 25 is no longer listed)
    "IN-DN": "26",
    "IN-DD": "26",
    "IN-MH": "27",  # MAHARASHTRA
    "IN-KA": "29",  # KARNATAKA
    "IN-GA": "30",  # GOA
    "IN-LD": "31",  # LAKSHADWEEP
    "IN-KL": "32",  # KERALA
    "IN-TN": "33",  # TAMIL NADU
    "IN-PY": "34",  # PUDUCHERRY
    "IN-AN": "35",  # ANDAMAN AND NICOBAR
    "IN-TS": "36",  # TELANGANA
    "IN-TG": "36",
    "IN-AP": "37",  # ANDHRA PRADESH
    "IN-LA": "38",  # LADAKH
}

# [E1] Master Codes / [E4]: Outward, Sub Type Export, Tax Invoice ([E1] Table 2 and [E5]: an
# export moves on a Tax Invoice from the seller to URP), Road, Regular vehicle.
_OUTWARD: Final = "O"
_SUB_EXPORT: Final = 3
_TAX_INVOICE: Final = "INV"
_ROAD: Final = 1
_REGULAR_VEHICLE: Final = "R"
# [E1] Validations item 17: "In case of export, the Bill-to state has to be 'Other Country'";
# [E1] Master Codes / [E3]: OTHER COUNTRY 99 ([E2]: 96 is taken too and stored as 99).
_OTHER_COUNTRY: Final = 99
# [E1] Master Codes Transaction Type 1 Regular; [E5] p.32: Regular is billing and movement
# between consignor and consignee, Bill To - Ship To (2) is goods moved to a third party.
# TODO(verify): whether an export moved to the port of exit is Regular (1) or Bill To - Ship To (2).
_REGULAR_TRANSACTION: Final = 1
# [E1] EWB Attributes `transDistance` Number(4), "Distance should be lesser than or equal to 4000
# KM" and Validations item 28. 0 asks the portal for its PIN-to-PIN distance ([E2]).
# TODO(verify): that the bulk upload treats a distance of 0 as the API does.
_DISTANCE_MAX: Final = 4000
_TRANSPORTER_NAME_MAX: Final = 25
# [E1] `docNo` Text(16); [E5] p.32: letters, digits, / and - only.
_EWB_DOC_NO: Final = re.compile(r"[A-Za-z0-9/-]{1,16}")
# [E1] `hsnCode`: "Valid 4 digits or 8 digits HSN code is allowed".
_EWB_HSN: Final = re.compile(r"(?!0+$)(?:[0-9]{4}|[0-9]{8})")
# [E1] `fromPincode` Number(6); [E1]/[E2] schema minimum 100000, maximum 999999.
_EWB_PIN: Final = re.compile(r"[1-9][0-9]{5}")
# [E4] "Valid Formats of Vehicle Numbers" ([E1] `vehicleNo` lists the same), at most 15 ([E1]).
_VEHICLE: Final = re.compile(
    r"[A-Z]{2}[0-9]{2}[0-9]{4}"  # AB121234
    r"|[A-Z]{2}[0-9]{2}[A-Z]{1,3}[0-9]{4}"  # AB12A1234, AB12AB1234, AB12ABC1234
    r"|[A-Z]{3}[0-9]{4}"  # ABC1234
    r"|[A-Z]{2}[0-9]{3}[A-Z][0-9]{4}"  # AB123A1234
    r"|DF[0-9A-Z]{6}"  # defence vehicle DFXXXXXX
    r"|(?:TM|BP|NP)[0-9A-Z]{5,13}"  # temporary RC, Bhutan, Nepal: at least 7 characters
)
# [E1] `quantity` and [E2] data structure "Decimal(8,2)"; amounts multipleOf 0.01; rates 0.001.
# TODO(verify): the e-way bill's rounding of quantities (2 decimals) and values (half up).
_EWB_QTY: Final = Decimal("0.01")

NO_PORT_PIN: Final = "The trip's destination PIN code {pin} isn't a 6-digit Indian PIN code."
NO_PORT_STATE: Final = (
    "The trip's destination state {region} isn't an Indian state or union territory."
)
EWB_NOT_EXPORT: Final = (
    "Set the invoice's tax treatment to an export treatment before drafting the e-way bill."
)
# Beyond the ticket's list: rules the portal refuses a bill on ([E1], [E2], [E4], [E5]).
EWB_SEZ_BUYER: Final = (
    "The buyer is in India. This file covers exports only; draft an SEZ supply's e-way bill on "
    "the portal."
)
EWB_NO_INR_RATE: Final = "Book an INR exchange rate on the invoice before drafting the e-way bill."
EWB_BAD_DOC_NO: Final = (
    "The invoice number {ref} doesn't meet the e-way bill's document number rules."
)
EWB_BAD_SELLER_PIN: Final = "The seller's PIN code {pin} isn't the 6 digits the e-way bill takes."
EWB_TOO_FAR: Final = "The trip's distance {km} km is over the 4000 km the e-way bill takes."
EWB_BAD_VEHICLE: Final = "The vehicle number {vehicle} isn't in a format the e-way bill takes."
EWB_BAD_HSN: Final = (
    "The HS code {code} on line {position} isn't the 4 or 8 digits the e-way bill takes."
)
EWB_NEGATIVE: Final = "Line {position} has a negative amount or quantity."
# [E1] Validations Table 1 lists the rates "applicable as on 1st October" (IGST 0, 0.1, 0.25, 3, 5,
# 12, 18, 28); it predates later rate changes, so the e-invoice file's rule is reused (`_rate_allowed`).
# TODO(verify): the GST rates the e-way bill portal accepts today.
EWB_RATE_NOT_ALLOWED: Final = (
    "The GST rate {rate}% on line {position} isn't one the e-way bill accepts."
)
# [E2] "Generation of E Way Bill using the E Way Bill API System will be blocked ... where the
# Supplier is enabled for E Invoice ... B2B and Export transactions where document date is equal to
# or greater than 01/10/2020 ... Such E Way Bills need to be generated either along with the IRN
# generation or with reference to the IRN using E Invoice System only".
# TODO(verify): whether the bulk upload refuses an export invoice of a supplier enabled for e-invoicing.
EWB_EINVOICE: Final = (
    "If you're enabled for e-invoicing, the portal may refuse an export invoice here: generate "
    "its e-way bill with the IRN on the e-invoice portal instead."
)


def _vehicle(value: str | None) -> str | None:
    """The vehicle number as the portal writes it: upper case, no spaces or hyphens."""
    text = re.sub(r"[\s-]", "", value or "").upper()
    return text or None


def _port_state(inp: GovFileInput) -> str | None:
    region = (inp.transport.to_region if inp.transport else None) or ""
    return ISO_3166_2_TO_GST_STATE.get(region.strip().upper())


def _ewb_line_problem(line: GovFileLine) -> str | None:
    if any(v is not None and v < 0 for v in (line.amount, line.quantity)):
        return EWB_NEGATIVE.format(position=line.position)
    rate = line.tax_rate_pct
    if rate is not None and not _rate_allowed(rate):
        return EWB_RATE_NOT_ALLOWED.format(rate=_num(rate), position=line.position)
    if _uqc(line.unit) is None:
        return NO_UQC.format(unit=line.unit or "", position=line.position)
    if not _EWB_HSN.fullmatch(_hsn(line.hs_code)):
        return EWB_BAD_HSN.format(code=line.hs_code or "", position=line.position)
    return None


def _ewb_problem(inp: GovFileInput) -> str | None:
    treatment = (inp.tax_treatment_code or "").strip().upper()
    if treatment not in (_LUT, _IGST_PAID):
        return EWB_NOT_EXPORT
    if _buyer_country(inp) == _IN:
        return EWB_SEZ_BUYER
    if _gstin(inp.seller) is None:
        return NO_SELLER_GSTIN
    if _fx(inp) is None:
        return EWB_NO_INR_RATE
    if not _EWB_DOC_NO.fullmatch(inp.ref or ""):
        return EWB_BAD_DOC_NO.format(ref=inp.ref or "")
    seller_pin = _pin(inp.seller.address.postal_code if inp.seller and inp.seller.address else None)
    if not _EWB_PIN.fullmatch(seller_pin):
        return EWB_BAD_SELLER_PIN.format(pin=seller_pin)
    transport = inp.transport
    port_pin = _pin(transport.to_postal_code if transport else None)
    if not _EWB_PIN.fullmatch(port_pin):
        return NO_PORT_PIN.format(pin=port_pin)
    if _port_state(inp) is None:
        region = (transport.to_region if transport else None) or ""
        return NO_PORT_STATE.format(region=region)
    distance = transport.distance_km if transport else None
    if distance is not None and distance > _DISTANCE_MAX:
        return EWB_TOO_FAR.format(km=distance)
    vehicle = _vehicle(transport.vehicle_number if transport else None)
    if vehicle is not None and not (len(vehicle) <= 15 and _VEHICLE.fullmatch(vehicle)):
        return EWB_BAD_VEHICLE.format(vehicle=vehicle)
    for line in inp.lines:
        if (found := _ewb_line_problem(line)) is not None:
            return found
    return None


def check_ewaybill(inputs: tuple[GovFileInput, ...]) -> tuple[GovFileInputProblem, ...]:
    """One problem per record that can't become a valid e-way bill (the first found)."""
    out: list[GovFileInputProblem] = []
    for inp in inputs:
        if (message := _ewb_problem(inp)) is not None:
            out.append(GovFileInputProblem(record_id=inp.record_id, message=message))
    return tuple(out)


def _put(block: dict[str, _Value], key: str, value: str | None, limit: int) -> None:
    """An optional text field, written only when it isn't blank, cut to the schema's width.
    TODO(verify): the characters e-way bill names and addresses may hold ([E1] lists letters,
    digits and @ # - / & . for addresses; the API page [E2] says # - / only)."""
    text = _text_field(value, limit)
    if text:
        block[key] = text


@dataclass(frozen=True, slots=True)
class _EwbItem:
    block: dict[str, _Value]
    taxable: Decimal
    igst: Decimal


def _ewb_item(n: int, line: GovFileLine, fx: Decimal, igst_paid: bool) -> _EwbItem:
    """[E1] `itemList` item in schema order. Taxable amount in rupees = line amount x the INR rate
    (as the e-invoice file); IGST only ([E1] Validations item 13: inter-State, the bill-to state
    being Other Country), its value 0 under LUT.
    TODO(verify): the IGST rate an export under LUT states on the e-way bill (the line's rate, value 0)."""
    assert line.amount is not None
    assert line.quantity is not None
    assert line.tax_rate_pct is not None
    uqc = _uqc(line.unit)
    assert uqc is not None  # checked
    taxable = _round(line.amount * fx, _CENTS)
    rate = line.tax_rate_pct
    igst = _round(taxable * rate / 100, _CENTS) if igst_paid else _ZERO
    block: dict[str, _Value] = {"itemNo": n}
    _put(block, "productName", line.description, 100)
    _put(block, "productDesc", line.description, 100)
    block.update(
        {
            "hsnCode": _hsn(line.hs_code),
            "quantity": _round(line.quantity, _EWB_QTY),
            "qtyUnit": uqc,
            "taxableAmount": taxable,
            "sgstRate": _ZERO,
            "cgstRate": _ZERO,
            "igstRate": rate.normalize(),
            "cessRate": _ZERO,
        }
    )
    return _EwbItem(block, taxable, igst)


def _bill(inp: GovFileInput) -> dict[str, _Value]:
    """[E1] one `billLists` entry in schema order. From: the seller's GSTIN and address, its state
    code the GSTIN's first two digits (as the e-invoice file). To: bill-to the foreign buyer (URP,
    Other Country, [E1] Table 2 and item 17); ship-to address the trip's destination, the port of
    exit ([E1] item 9: toPincode and actualToStateCode are the ship-to's; [E6] note 3)."""
    seller, transport, fx = inp.seller, inp.transport, _fx(inp)
    assert seller is not None
    assert seller.address is not None
    assert transport is not None
    assert transport.distance_km is not None
    assert inp.issue_date is not None
    assert fx is not None
    gstin = _gstin(seller)
    port_state = _port_state(inp)
    assert gstin is not None  # checked
    assert port_state is not None  # checked
    igst_paid = (inp.tax_treatment_code or "").strip().upper() == _IGST_PAID
    items = [_ewb_item(n, ln, fx, igst_paid) for n, ln in enumerate(inp.lines, start=1)]
    total = sum((i.taxable for i in items), _ZERO)
    igst = sum((i.igst for i in items), _ZERO)
    address = seller.address
    bill: dict[str, _Value] = {
        "userGstin": gstin,  # [E1] Validations item 1: the supplier generates it
        "supplyType": _OUTWARD,
        "subSupplyType": _SUB_EXPORT,
        "docType": _TAX_INVOICE,
        "docNo": inp.ref or "",
        "docDate": _dmy(inp.issue_date),
        "transType": _REGULAR_TRANSACTION,
        "fromGstin": gstin,
    }
    _put(bill, "fromTrdName", seller.name, 100)
    _put(bill, "fromAddr1", address.line1, 120)
    _put(bill, "fromAddr2", address.line2, 120)
    _put(bill, "fromPlace", address.city, 50)
    state = int(gstin[:2])
    bill.update(
        {
            "actualFromStateCode": state,
            "fromPincode": int(_pin(address.postal_code)),
            "fromStateCode": state,
            "toGstin": _URP,
        }
    )
    _put(bill, "toTrdName", inp.buyer.name if inp.buyer else None, 100)
    bill.update(
        {
            "toPincode": int(_pin(transport.to_postal_code)),
            "actualToStateCode": int(port_state),
            "toStateCode": _OTHER_COUNTRY,
            "totalValue": total,
            "cgstValue": _ZERO,
            "sgstValue": _ZERO,
            "igstValue": igst,
            "cessValue": _ZERO,
            "totInvValue": total + igst,  # [E1] item 32: assessable value plus tax
        }
    )
    vehicle = _vehicle(transport.vehicle_number)
    if vehicle is not None:
        bill["transMode"] = _ROAD  # Part B: [E1] item 15, the vehicle number on a road trip
    bill["transDistance"] = transport.distance_km
    # [E1] "EWB Attributes" `transporterName` Text(25); its "Schema" sheet says maxLength 100.
    # TODO(verify): the transporter name's width (25 or 100); cut to 25, which meets both.
    _put(bill, "transporterName", transport.transporter_name, _TRANSPORTER_NAME_MAX)
    if vehicle is not None:
        bill["vehicleNo"] = vehicle
        bill["vehicleType"] = _REGULAR_VEHICLE  # [E1] item 21
    if items:
        bill["mainHsnCode"] = _hsn(inp.lines[0].hs_code)
    bill["itemList"] = [i.block for i in items]
    return bill


def build_ewaybill(inputs: tuple[GovFileInput, ...], on: date) -> bytes:
    """The bulk-generation file: `version` and one `billLists` entry per invoice in input order
    ([E1] Schema and Sample JSON). `on` isn't written: the document date is the invoice's own."""
    del on
    document: dict[str, _Value] = {
        "version": EWAYBILL_JSON_VERSION,
        "billLists": [_bill(inp) for inp in inputs],
    }
    return _dump(document).encode("utf-8")


EWAYBILL_JSON: Final = GovFileKind(
    code="IN_EWAYBILL_JSON",
    name="E-way bill upload file",
    direction=GovFileDirection.EXPORT_FILE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.JSON,
    schema_version=EWAYBILL_JSON_VERSION,
    required_fields=(
        "issue_date",
        "tax_treatment_code",
        "seller.tax_ids",
        "seller.address.postal_code",
        "lines",
        "lines[].hs_code",
        "lines[].quantity",
        "lines[].unit",
        "lines[].amount",
        "transport.to_postal_code",
        "transport.to_region",
        # [E1] `transDistance` is mandatory; 0 asks the portal to compute it ([E2]).
        "transport.distance_km",
        # [E1] Validations item 13: an inter-State bill states the IGST rate.
        "lines[].tax_rate_pct",
    ),
    build=build_ewaybill,
    check=check_ewaybill,
    notes=(
        "Record the port of exit's PIN code, state and road distance on the shipment's "
        "pre-carriage trip first. Upload this file on the e-way bill portal (Bulk Generation), then "
        "type each EWB number and its validity into the trip's permit fields.",
        EWB_EINVOICE,
    ),
    provenance=to_verify(
        EWB_ATTRIBUTES,
        EWB_API,
        EWB_STATE_CODES,
        EWB_MASTER_CODES,
        EWB_USER_MANUAL,
        EWB_01,
        what=(
            "Confirm the bulk file's version string, Regular against Bill To - Ship To for an "
            "export moved to the port, a distance of 0 in the bulk upload, the LUT IGST rate, the "
            "rounding of quantities and values, the ISO 3166-2 side of the state table, the "
            "e-invoice block for bulk uploads and the characters names and addresses may hold."
        ),
    ),
)


GOV_FILE_KINDS: Final = (EINVOICE_RESPONSE, EINVOICE_JSON, EWAYBILL_JSON)  # --- #639 EWAYBILL_JSON

__all__ = [
    "EINVOICE_JSON",
    "EINVOICE_RESPONSE",
    "EWAYBILL_JSON",  # --- #639
    "GOV_FILE_KINDS",
    "ISO_3166_2_TO_GST_STATE",
    "REC20_TO_UQC",
    "build_einvoice",
    "build_ewaybill",  # --- #639
    "check_einvoice",
    "check_ewaybill",
    "parse_einvoice_response",
]
