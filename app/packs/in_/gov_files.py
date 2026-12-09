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

Only the response kind is declared. The upload file (`IN_EINVOICE_JSON`) is left out: [S4]
makes each item's GST rate (`ItemList.Item.GstRt`, INV-01 A.1.2.15 "GST_Rate", "the GST rate
... that applies to the invoiced item") mandatory for every supply type, exports without
payment included, and EximFlow holds no GST rate on any line (#340 stop condition).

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
from decimal import Decimal
from typing import Final

from app.packs.facts import to_verify
from app.packs.gov_files import (
    GovFileDirection,
    GovFileFormat,
    GovFileFormatError,
    GovFileKind,
    GovFileRecordType,
    GovFileResponseRow,
    GovFileUpload,
)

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

GOV_FILE_KINDS: Final = (EINVOICE_RESPONSE,)

__all__ = ["EINVOICE_RESPONSE", "GOV_FILE_KINDS", "parse_einvoice_response"]
