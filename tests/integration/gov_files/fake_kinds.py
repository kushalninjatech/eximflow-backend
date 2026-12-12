"""Synthetic government file kinds for the API tests (never under `app/packs`): an IN invoice
upload file and its JSON and CSV response files, an IN shipment file, and an IT-only EU file.

`patched_get_pack` returns the real packs with these kinds added: IN gets the IN kinds, and the
EU pack gets the IT kind and is narrowed to the member state with the real `narrowed_to`.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from datetime import date

from defusedxml import ElementTree as SafeXml

from app.packs.base import CountryPack
from app.packs.facts import to_verify, verified
from app.packs.gov_files import (
    GovFileDirection,
    GovFileFormat,
    GovFileFormatError,
    GovFileInput,
    GovFileInputProblem,
    GovFileKind,
    GovFileRecordType,
    GovFileResponseRow,
    GovFileUpload,
)

SOURCE = "https://example.test/synthetic-portal-spec"
FLAGGED = "Flagged"  # a buyer whose name starts with this fails the kind's cross-field check
CHECK_MESSAGE = "The synthetic portal refuses this buyer."

BUILD_CALLS: list[tuple[tuple[GovFileInput, ...], date]] = []


def build(inputs: tuple[GovFileInput, ...], on: date) -> bytes:
    BUILD_CALLS.append((inputs, on))
    body = {
        "generated_on": on.isoformat(),
        "documents": [
            {
                "number": i.ref,
                "buyer": i.buyer.name if i.buyer else None,
                "lines": [{"hs": line.hs_code, "qty": str(line.quantity)} for line in i.lines],
            }
            for i in inputs
        ],
    }
    return json.dumps(body, sort_keys=True).encode()


def check(inputs: tuple[GovFileInput, ...]) -> tuple[GovFileInputProblem, ...]:
    return tuple(
        GovFileInputProblem(record_id=i.record_id, message=CHECK_MESSAGE)
        for i in inputs
        if i.buyer is not None and (i.buyer.name or "").startswith(FLAGGED)
    )


def parse_json(upload: GovFileUpload) -> tuple[GovFileResponseRow, ...]:
    try:
        payload = json.loads(upload.data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GovFileFormatError("unreadable", "not JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise GovFileFormatError("wrong_shape", "no results list")
    return tuple(
        GovFileResponseRow(
            line=n,
            identifier=item.get("invoice_no"),
            reference=item.get("irn"),
            qr=item.get("qr"),
            problem=item.get("error"),
        )
        for n, item in enumerate(payload["results"], start=1)
    )


def parse_csv(upload: GovFileUpload) -> tuple[GovFileResponseRow, ...]:
    if upload.headers is None or upload.rows is None:
        raise GovFileFormatError("unreadable", "the core didn't read the table")
    if "invoice_no" not in upload.headers or "irn" not in upload.headers:
        raise GovFileFormatError("wrong_shape", "missing columns")
    at = {h: n for n, h in enumerate(upload.headers)}
    return tuple(
        GovFileResponseRow(
            line=number,
            identifier=cells[at["invoice_no"]] or None,
            reference=cells[at["irn"]] or None,
        )
        for number, cells in upload.rows
    )


def parse_xml(upload: GovFileUpload) -> tuple[GovFileResponseRow, ...]:
    """`<results><result invoice_no=".." irn=".."/></results>`, read with defusedxml; malformed
    or hostile XML raises whatever the parser raises (the core turns it into 422)."""
    root = SafeXml.fromstring(upload.data)
    return tuple(
        GovFileResponseRow(line=n, identifier=r.get("invoice_no"), reference=r.get("irn"))
        for n, r in enumerate(root.iter("result"), start=1)
    )


EXPORT = GovFileKind(
    code="TEST_EINV_JSON",
    name="Test e-invoice upload",
    direction=GovFileDirection.EXPORT_FILE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.JSON,
    schema_version="1.0",
    required_fields=("ref", "buyer.address.line1", "lines[].hs_code"),
    build=build,
    check=check,
    provenance=to_verify(SOURCE, what="the synthetic portal's schema"),
)
RESPONSE = GovFileKind(
    code="TEST_EINV_RESPONSE",
    name="Test e-invoice response",
    direction=GovFileDirection.IMPORT_RESPONSE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.JSON,
    schema_version="1.0",
    parse=parse_json,
    e_invoice_scheme="IRN",
    provenance=verified(SOURCE),
)
RESPONSE_CSV = GovFileKind(
    code="TEST_EINV_RESPONSE_CSV",
    name="Test e-invoice response (CSV)",
    direction=GovFileDirection.IMPORT_RESPONSE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.CSV,
    schema_version="1.0",
    parse=parse_csv,
    e_invoice_scheme="IRN",
    provenance=to_verify(SOURCE, what="the synthetic portal's columns"),
)
RESPONSE_XML = GovFileKind(
    code="TEST_EINV_RESPONSE_XML",
    name="Test e-invoice response (XML)",
    direction=GovFileDirection.IMPORT_RESPONSE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.XML,
    schema_version="1.0",
    parse=parse_xml,
    e_invoice_scheme="IRN",
    provenance=to_verify(SOURCE, what="the synthetic portal's XML"),
)
# A response kind whose references EximFlow has no contract for yet.
RESPONSE_UNSUPPORTED = GovFileKind(
    code="TEST_ACK_RESPONSE",
    name="Test acknowledgement",
    direction=GovFileDirection.IMPORT_RESPONSE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.JSON,
    schema_version="1.0",
    parse=parse_json,
    provenance=verified(SOURCE),
)
SHIPMENT = GovFileKind(
    code="TEST_EWB_JSON",
    name="Test transport upload",
    direction=GovFileDirection.EXPORT_FILE,
    record_type=GovFileRecordType.SHIPMENT,
    format=GovFileFormat.JSON,
    schema_version="2.1",
    required_fields=("ref", "transport.mode"),
    build=build,
    provenance=to_verify(SOURCE, what="the synthetic transport schema"),
)
IT_ONLY = GovFileKind(
    code="TEST_IT_XML",
    name="Test Italian upload",
    direction=GovFileDirection.EXPORT_FILE,
    record_type=GovFileRecordType.INVOICE,
    format=GovFileFormat.XML,
    schema_version="1.2.2",
    required_fields=("ref",),
    build=build,
    member_state="IT",
    provenance=to_verify(SOURCE, what="the synthetic Italian schema"),
)
IN_KINDS = (EXPORT, RESPONSE, RESPONSE_CSV, RESPONSE_XML, RESPONSE_UNSUPPORTED, SHIPMENT)


def patched_get_pack(
    real: Callable[[str | None], CountryPack],
) -> Callable[[str | None], CountryPack]:
    def get_pack(code: str | None) -> CountryPack:
        pack = real(code)
        if pack.code == "IN":
            return dataclasses.replace(pack, gov_file_kinds=IN_KINDS)
        if pack.code == "EU" and pack.member_state is not None:
            eu = dataclasses.replace(real("EU"), gov_file_kinds=(IT_ONLY,))
            narrowed = eu.narrowed_to(pack.member_state).gov_file_kinds
            return dataclasses.replace(pack, gov_file_kinds=narrowed)
        return pack

    return get_pack
