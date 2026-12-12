"""India government data files (#340): reading the IRP's signed JSON back (IN_EINVOICE_RESPONSE).

The fixture `tests/fixtures/in_einvoice/irp-signed-response.json` is synthetic, shaped like the
IRP's published answer https://einvoice1.gst.gov.in/Documents/SampleJson.json (read 2026-12-09):
`AckNo`, `AckDt`, `Irn`, `SignedInvoice`, `SignedQRCode`, `Status`, with JWT payloads like the
sample's (`{"data": "<json>", "iss": "NIC"}`) and synthetic GSTINs (`tests/packs/synth.py`).

The upload file (`IN_EINVOICE_JSON`) is not declared: the IRP schema makes each item's GST rate
mandatory and EximFlow holds none (see `app/packs/in_/gov_files.py`).
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.core.rules_constants import FactStatus
from app.packs.gov_files import (
    GovFileDirection,
    GovFileFormat,
    GovFileFormatError,
    GovFileKind,
    GovFileRecordType,
    GovFileUpload,
)
from app.packs.in_.gov_files import (
    BAD_IRN,
    EINVOICE_RESPONSE,
    GOV_FILE_KINDS,
    IRN_MISMATCH,
    NO_IRN,
    NO_STATUS,
    UNSIGNED,
    parse_einvoice_response,
)
from app.packs.registry import get_pack

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "in_einvoice"
SIGNED = FIXTURE / "irp-signed-response.json"


def irn(seed: str) -> str:
    return (uuid.uuid5(uuid.NAMESPACE_URL, seed).hex * 2)[:64]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def jwt(data: dict[str, Any]) -> str:
    head = {"alg": "RS256", "kid": "SYNTHETIC", "typ": "JWT"}
    body = {"data": json.dumps(data), "iss": "NIC"}
    return ".".join(
        [_b64(json.dumps(head).encode()), _b64(json.dumps(body).encode()), _b64(b"synthetic")]
    )


SELLER = "24KCNJD4522E4Z1"  # tests/packs/synth.py gstin(random.Random(340), "24")


def result(
    number: str | None,
    seed: str,
    *,
    typ: str = "INV",
    dt: str = "09/12/2026",
    signed_irn: str | None = None,
    **kw: Any,
) -> dict[str, Any]:
    reference = irn(seed)
    invoice: dict[str, Any] = {
        "Irn": signed_irn or reference,
        "DocDtls": {"Typ": typ, "Dt": dt},
        "SellerDtls": {"Gstin": SELLER},
    }
    if number is not None:
        invoice["DocDtls"]["No"] = number
    return {
        "AckNo": 112610000000001,
        "AckDt": "2026-12-09 11:05:00",
        "Irn": reference,
        "SignedInvoice": jwt(invoice),
        "SignedQRCode": jwt({"DocNo": number or "", "Irn": reference}),
        "Status": "ACT",
        **kw,
    }


def upload(payload: object) -> GovFileUpload:
    return GovFileUpload(data=json.dumps(payload).encode(), filename="irp.json")


def test_ac3_parse_response() -> None:
    rows = parse_einvoice_response(GovFileUpload(data=SIGNED.read_bytes(), filename="irp.json"))
    assert [r.line for r in rows] == [1, 2]
    first = rows[0]
    assert first.identifier == "EXP/26-27/0098"
    assert first.reference == irn("irp-fixture-0098")
    assert first.acknowledgement == "112610000000098"
    assert first.acknowledged_on == date(2026, 12, 9)
    assert first.qr is not None
    assert first.qr.count(".") == 2
    assert first.problem is None
    assert (first.seller_tax_id, first.document_type) == (SELLER, "INV")
    assert first.document_date == date(2026, 12, 9)
    assert rows[1].identifier == "EXP/26-27/0101"

    # One object on its own (the published single-document shape) is read too.
    [single] = parse_einvoice_response(upload(result("EXP/26-27/0200", "single")))
    assert (single.identifier, single.reference) == ("EXP/26-27/0200", irn("single"))

    # No signed invoice: the signed QR code's DocNo, DocTyp, DocDt, SellerGstin and Irn are used.
    fallback = result(None, "qr")
    del fallback["SignedInvoice"]
    fallback["SignedQRCode"] = jwt(
        {
            "DocNo": "EXP/26-27/0300",
            "DocTyp": "CRN",
            "DocDt": "08/12/2026",
            "SellerGstin": SELLER,
            "Irn": irn("qr"),
        }
    )
    [qr_row] = parse_einvoice_response(upload([fallback]))
    assert (qr_row.identifier, qr_row.reference) == ("EXP/26-27/0300", irn("qr"))
    assert (qr_row.document_type, qr_row.document_date) == ("CRN", date(2026, 12, 8))

    # An upper-case IRN is stored lower-case.
    upper = result("EXP/26-27/0301", "upper", Irn=irn("upper").upper())
    assert parse_einvoice_response(upload([upper]))[0].reference == irn("upper")


def test_ac3_refused_and_odd_results_are_problems() -> None:
    refused = {
        "AckNo": None,
        "Irn": None,
        "ErrorDetails": [{"ErrorCode": "2150", "ErrorMessage": "Duplicate IRN"}],
    }
    bare = {"Irn": None, "Status": None}
    bad = result("EXP/26-27/0400", "bad", Irn="not-an-irn")
    cancelled = result("EXP/26-27/0401", "cnl", Status="CNL")
    no_status = result("EXP/26-27/0402", "nostatus")
    del no_status["Status"]
    swapped = result("EXP/26-27/0403", "outer", signed_irn=irn("inner"))
    rows = parse_einvoice_response(upload([refused, bare, bad, cancelled, no_status, swapped]))
    assert rows[0].problem is not None
    assert "Duplicate IRN" in rows[0].problem
    assert rows[1].problem == NO_IRN
    assert rows[2].problem == BAD_IRN
    assert rows[2].identifier == "EXP/26-27/0400"
    assert rows[3].problem is not None
    assert "CNL" in rows[3].problem
    assert rows[4].problem == NO_STATUS
    assert rows[5].problem == IRN_MISMATCH
    assert rows[5].identifier == "EXP/26-27/0403"
    assert all(r.reference is None and r.qr is None for r in rows)


def test_ac3_garbled_tokens_are_a_problem() -> None:
    odd = result("EXP/26-27/0500", "odd", SignedInvoice="a.%%%.b", SignedQRCode="nope")
    [row] = parse_einvoice_response(upload([odd]))
    assert row.identifier is None
    assert row.reference is None
    assert row.problem == UNSIGNED


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"\xff\xfe not json", "unreadable"),
        (b"{not json", "unreadable"),
        (b"[]", "empty"),
        (b'"text"', "wrong_shape"),
        (b'[{"results": []}]', "wrong_shape"),
        (b"[1, 2]", "wrong_shape"),
    ],
)
def test_ac3_not_a_response_raises(data: bytes, code: str) -> None:
    with pytest.raises(GovFileFormatError) as err:
        parse_einvoice_response(GovFileUpload(data=data, filename="x.json"))
    assert err.value.code == code


def test_ac3_no_float_from_the_file() -> None:
    [row] = parse_einvoice_response(upload([result("EXP/26-27/0600", "f", AckNo=1.5)]))
    assert row.acknowledgement == "1.5"


def test_ac4_pack_declares_the_kind() -> None:
    pack = get_pack("IN")
    assert pack.gov_file_kind("IN_EINVOICE_RESPONSE") is EINVOICE_RESPONSE
    assert {k.code for k in pack.gov_file_kinds} >= {"IN_EINVOICE_RESPONSE"}


def test_ac5_kinds_to_verify() -> None:
    kind = EINVOICE_RESPONSE
    assert kind in GOV_FILE_KINDS
    assert kind.direction is GovFileDirection.IMPORT_RESPONSE
    assert kind.record_type is GovFileRecordType.INVOICE
    assert kind.format is GovFileFormat.JSON
    assert kind.e_invoice_scheme == "IRN"
    assert kind.seller_tax_id_type == "GSTIN"
    assert kind.invoice_document_types == ("INV",)
    assert kind.status is FactStatus.TO_VERIFY
    sources = kind.provenance.sources
    assert sources
    assert all(
        s.startswith(("https://einvoice1.gst.gov.in/", "https://www.gstcouncil.gov.in/"))
        for s in sources
    )
    keys = {key for key, _ in get_pack("IN").keyed_facts()}
    assert "gov_file:IN_EINVOICE_RESPONSE" in keys  # register anchor: pack:IN:gov_file:<CODE>


def test_only_response_kinds_check_seller_and_type() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="response kind"):
        GovFileKind(
            code="SYN_EXPORT",
            name="Synthetic",
            direction=GovFileDirection.EXPORT_FILE,
            record_type=GovFileRecordType.INVOICE,
            format=GovFileFormat.JSON,
            schema_version="1",
            build=lambda inputs, on: b"",
            seller_tax_id_type="GSTIN",
            provenance=EINVOICE_RESPONSE.provenance,
        )
    with pytest.raises(ValueError, match="listed once"):
        replace(EINVOICE_RESPONSE, invoice_document_types=("INV", "INV"))
    with pytest.raises(ValueError, match="UPPER_SNAKE"):
        replace(EINVOICE_RESPONSE, seller_tax_id_type="gstin")
