"""India e-way bill upload file (#639): `IN_EWAYBILL_JSON` for the trip to the port of exit.

The schema fixture `tests/fixtures/in_ewaybill/ewb-bulk-schema.json` is sheet "Schema" of
https://docs.ewaybillgst.gov.in/Documents/bulkewb/EWB_Attributes_new.xlsx (read 2026-12-12,
verbatim). The validator below walks its `properties` / `items` / `required` / `type` /
`minLength` / `maxLength` / `pattern` / `enum` / `minimum` / `maximum` / `multipleOf` keys (no
`jsonschema` import). Two quirks of the published schema are handled as the same workbook's other
sheets say: `toGstin` "URP" (sheets "EWB Attributes" and "Validations" item 8, Table 2: an export
goes to URP, though the schema asks 15 characters), and `transType`'s enum written as strings
for a number.

Synthetic data only: GSTINs from `tests/packs/synth.py`, invented names and addresses.
"""

from __future__ import annotations

import json
import random
import re
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.core.rules_constants import FactStatus
from app.packs.gov_files import (
    GovFileAddress,
    GovFileDirection,
    GovFileFormat,
    GovFileInput,
    GovFileLine,
    GovFileParty,
    GovFileRecordType,
    GovFileTaxId,
    GovFileTransport,
)
from app.packs.in_.gov_files import (
    EWAYBILL_JSON,
    EWB_BAD_DOC_NO,
    EWB_BAD_HSN,
    EWB_BAD_VEHICLE,
    EWB_NO_INR_RATE,
    EWB_NOT_EXPORT,
    EWB_SEZ_BUYER,
    EWB_TOO_FAR,
    GOV_FILE_KINDS,
    ISO_3166_2_TO_GST_STATE,
    NO_PORT_PIN,
    NO_PORT_STATE,
    NO_SELLER_GSTIN,
    NO_UQC,
    build_ewaybill,
    check_ewaybill,
)
from app.packs.registry import get_pack
from scripts import verify_report as vr
from tests.packs.synth import gstin

SCHEMA = Path(__file__).resolve().parents[1] / "fixtures" / "in_ewaybill" / "ewb-bulk-schema.json"
SELLER_GSTIN = gstin(random.Random(639), "24")
ON = date(2026, 12, 12)
FX = Decimal("83.2150")


# ---------------------------------------------------------------- builders


def seller(**kw: Any) -> GovFileParty:
    base: dict[str, Any] = {
        "name": "Synthetic Solvents Private Limited",
        "country": "IN",
        "address": GovFileAddress(
            line1="Plot 7, GIDC Estate",
            line2="Synthetic Road",
            city="Ankleshwar",
            postal_code="393 002",
            country="IN",
        ),
        "tax_ids": (GovFileTaxId(type="GSTIN", value=SELLER_GSTIN),),
    }
    return GovFileParty(**{**base, **kw})


def foreign_buyer(**kw: Any) -> GovFileParty:
    base: dict[str, Any] = {
        "name": "Rhein Chemie Synthetic GmbH",
        "country": "DE",
        "address": GovFileAddress(line1="Industriestrasse 1", city="Koeln", country="DE"),
        "tax_ids": (GovFileTaxId(type="VAT", value="DE987654328"),),
    }
    return GovFileParty(**{**base, **kw})


def line(position: int, **kw: Any) -> GovFileLine:
    base: dict[str, Any] = {
        "position": position,
        "description": "Acetone 99.5% min, 160 kg drums",
        "hs_code": "29141100",
        "quantity": Decimal("1000"),
        "unit": "KGM",
        "unit_value": Decimal("12.4500"),
        "amount": Decimal("12450.00"),
        "currency": "USD",
        "tax_rate_pct": Decimal("18.0000"),
    }
    return GovFileLine(**{**base, **kw})


LINES = (
    line(1),
    line(
        2,
        description="Synthetic sample drum",
        hs_code="2914.11.00",
        quantity=Decimal("10"),
        unit="PCS",
        unit_value=Decimal("3.0000"),
        amount=Decimal("30.00"),
        tax_rate_pct=Decimal("12"),
    ),
)


def transport(**kw: Any) -> GovFileTransport:
    base: dict[str, Any] = {
        "mode": "sea",
        "origin_country": "IN",
        "destination_country": "DE",
        "vehicle_number": "gj 06 ab 1234",
        "transporter_name": "Synthetic Roadways",
        "to_postal_code": "361 008",
        "to_region": "IN-GJ",
        "distance_km": 312,
    }
    return GovFileTransport(**{**base, **kw})


def invoice(ref: str = "EXP/26-27/0098", **kw: Any) -> GovFileInput:
    base: dict[str, Any] = {
        "record_id": uuid.uuid5(uuid.NAMESPACE_URL, f"ewb-{ref}"),
        "record_type": GovFileRecordType.INVOICE,
        "ref": ref,
        "issue_date": date(2026, 12, 9),
        "currency": "USD",
        "total_amount": Decimal("12480.00"),
        "trade_direction": "export",
        "tax_treatment_code": "EXPORT_LUT",
        "buyer_reference": None,
        "seller": seller(),
        "buyer": foreign_buyer(),
        "lines": LINES,
        "declaration": None,
        "transport": transport(),
        "entity_country": "IN",
        "fx_rate": FX,
        "fx_base_currency": "INR",
    }
    return GovFileInput(**{**base, **kw})


def bills(*inputs: GovFileInput) -> list[dict[str, Any]]:
    raw = build_ewaybill(tuple(inputs), ON)
    parsed = json.loads(raw.decode("utf-8"), parse_float=Decimal)
    validate(parsed)
    found: list[dict[str, Any]] = parsed["billLists"]
    return found


# ---------------------------------------------------------------- the schema walker


def _schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(SCHEMA.read_text(encoding="utf-8"), parse_float=Decimal)
    return loaded


def _check(value: Any, rule: dict[str, Any], path: str) -> None:
    if "items" in rule:
        assert isinstance(value, list), path
        assert value, path
        items = rule["items"]
        item_rule = items[0] if isinstance(items, list) else items
        for n, item in enumerate(value):
            _check(item, item_rule, f"{path}[{n}]")
        return
    if "properties" in rule:
        assert isinstance(value, dict), path
        props = rule["properties"]
        for key in rule.get("required", []):
            assert key in value, f"{path}.{key} is required"
        for key, item in value.items():
            assert key in props, f"{path}.{key} isn't in the schema"
            _check(item, props[key], f"{path}.{key}")
        return
    kind = rule["type"]
    if kind == "string":
        assert isinstance(value, str), path
        if path.endswith(".toGstin") and value == "URP":
            return  # the workbook's other sheets: an export goes to URP
        assert rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 10**6), path
        if "pattern" in rule:
            assert re.search(rule["pattern"], value), f"{path}={value!r} vs {rule['pattern']}"
        if "enum" in rule:
            assert value in rule["enum"], path
    elif kind in ("number", "integer"):
        assert isinstance(value, int | Decimal), path
        assert not isinstance(value, bool | float), path
        if kind == "integer":
            assert isinstance(value, int), path
        if "minimum" in rule:
            assert value >= Decimal(str(rule["minimum"])), path
        if "maximum" in rule:
            assert value <= Decimal(str(rule["maximum"])), path
        if "multipleOf" in rule:
            assert Decimal(value) % Decimal(str(rule["multipleOf"])) == 0, path
        if "enum" in rule:
            assert str(value) in {str(e) for e in rule["enum"]}, path
    else:
        raise AssertionError(f"{path}: schema type {kind!r} not handled")


def validate(document: dict[str, Any]) -> None:
    _check(document, _schema(), "$")


# ---------------------------------------------------------------- AC4


def test_ac4_build_export() -> None:
    first, second = bills(invoice(), invoice("EXP/26-27/0099"))
    assert first == {
        "userGstin": SELLER_GSTIN,
        "supplyType": "O",
        "subSupplyType": 3,
        "docType": "INV",
        "docNo": "EXP/26-27/0098",
        "docDate": "09/12/2026",
        "transType": 1,
        "fromGstin": SELLER_GSTIN,
        "fromTrdName": "Synthetic Solvents Private Limited",
        "fromAddr1": "Plot 7, GIDC Estate",
        "fromAddr2": "Synthetic Road",
        "fromPlace": "Ankleshwar",
        "actualFromStateCode": 24,
        "fromPincode": 393002,
        "fromStateCode": 24,
        "toGstin": "URP",
        "toTrdName": "Rhein Chemie Synthetic GmbH",
        "toPincode": 361008,
        "actualToStateCode": 24,
        "toStateCode": 99,
        "totalValue": Decimal("1038523.20"),
        "cgstValue": 0,
        "sgstValue": 0,
        "igstValue": 0,
        "cessValue": 0,
        "totInvValue": Decimal("1038523.20"),
        "transMode": 1,
        "transDistance": 312,
        "transporterName": "Synthetic Roadways",
        "vehicleNo": "GJ06AB1234",
        "vehicleType": "R",
        "mainHsnCode": "29141100",
        "itemList": [
            {
                "itemNo": 1,
                "productName": "Acetone 99.5% min, 160 kg drums",
                "productDesc": "Acetone 99.5% min, 160 kg drums",
                "hsnCode": "29141100",
                "quantity": 1000,
                "qtyUnit": "KGS",
                "taxableAmount": Decimal("1036026.75"),  # 12450.00 USD x 83.2150
                "sgstRate": 0,
                "cgstRate": 0,
                "igstRate": 18,
                "cessRate": 0,
            },
            {
                "itemNo": 2,
                "productName": "Synthetic sample drum",
                "productDesc": "Synthetic sample drum",
                "hsnCode": "29141100",
                "quantity": 10,
                "qtyUnit": "PCS",
                "taxableAmount": Decimal("2496.45"),
                "sgstRate": 0,
                "cgstRate": 0,
                "igstRate": 12,
                "cessRate": 0,
            },
        ],
    }
    # Two invoices give two bills, in input order.
    assert second["docNo"] == "EXP/26-27/0099"


def test_ac4_build_igst_paid_and_edges() -> None:
    [bill] = bills(invoice(tax_treatment_code="EXPORT_IGST_PAID"))
    # 1036026.75 x 18% = 186484.815 -> .82; 2496.45 x 12% = 299.574 -> .57 (half up).
    assert bill["igstValue"] == Decimal("186784.39")
    assert bill["totInvValue"] == Decimal("1225307.59")
    # No vehicle: no Part B (the portal gives a number without validity); INR at rate 1;
    # distance 0 asks the portal for its PIN-to-PIN distance; a state by its superseded ISO code.
    [bill] = bills(
        invoice(
            currency="INR",
            fx_rate=None,
            fx_base_currency=None,
            transport=transport(
                vehicle_number=None,
                transporter_name=None,
                distance_km=0,
                to_region="in-tg",
                to_postal_code="500 001",
            ),
        )
    )
    assert bill["totalValue"] == Decimal("12480.00")
    assert bill["actualToStateCode"] == 36
    assert bill["transDistance"] == 0
    assert not {"transMode", "vehicleNo", "vehicleType", "transporterName"} & set(bill)
    # Quantities round half up to 2 decimals.
    [bill] = bills(invoice(lines=(line(1, quantity=Decimal("1000.125")),)))
    assert bill["itemList"][0]["quantity"] == Decimal("1000.13")


def test_ac4_transporter_name_width() -> None:
    # EWB Attributes `transporterName` Text(25) (the Schema sheet says 100): cut to 25.
    long_name = "Synthetic Roadways and Logistics Private Limited"
    [bill] = bills(invoice(transport=transport(transporter_name=long_name)))
    assert bill["transporterName"] == long_name[:25]
    assert len(bill["transporterName"]) == 25


def test_ac4_deterministic() -> None:
    inputs = (invoice(), invoice("EXP/26-27/0099", tax_treatment_code="EXPORT_IGST_PAID"))
    first = build_ewaybill(inputs, ON)
    assert first == build_ewaybill(inputs, ON)
    assert first == build_ewaybill(inputs, date(2027, 1, 1))  # the run date isn't written
    text = first.decode("utf-8")
    assert text.startswith('{"version":"1.0.0621","billLists":[{"userGstin":')
    assert '"taxableAmount":1036026.75' in text
    assert '"igstRate":18,' in text
    assert "e+" not in text.lower()
    # Key order is the schema's, not sorted.
    order = list(_schema()["properties"]["billLists"]["items"]["properties"])
    keys = list(json.loads(text)["billLists"][0])  # dicts keep the file's order
    assert keys == [k for k in order if k in keys]


def test_ac4_state_table_covers_the_official_list() -> None:
    # https://docs.ewaybillgst.gov.in/apidocs/state-code.html (read 2026-12-12): every state and
    # union territory code but 97 (Other Territory) and 99 (Other Country).
    official = {str(n) for n in (*range(1, 25), 26, 27, *range(29, 39))}
    assert set(ISO_3166_2_TO_GST_STATE.values()) == official
    assert ISO_3166_2_TO_GST_STATE["IN-GJ"] == "24"
    assert all(re.fullmatch(r"IN-[A-Z]{2}", k) for k in ISO_3166_2_TO_GST_STATE)


# ---------------------------------------------------------------- AC5


def _problem(inp: GovFileInput) -> str | None:
    found = check_ewaybill((inp,))
    if not found:
        return None
    [problem] = found
    assert problem.record_id == inp.record_id
    return problem.message


def test_ac5_check_problems() -> None:
    assert check_ewaybill((invoice(), invoice("EXP/26-27/0099"))) == ()
    assert _problem(invoice(transport=transport(to_postal_code="36100"))) == (
        "The trip's destination PIN code 36100 isn't a 6-digit Indian PIN code."
    )
    assert _problem(invoice(transport=transport(to_postal_code="SW1A 1AA"))) == (
        NO_PORT_PIN.format(pin="SW1A1AA")
    )
    assert _problem(invoice(transport=transport(to_region="DE-HH"))) == (
        "The trip's destination state DE-HH isn't an Indian state or union territory."
    )
    assert _problem(invoice(transport=transport(to_region="IN-XX"))) == (
        NO_PORT_STATE.format(region="IN-XX")
    )
    assert _problem(invoice(tax_treatment_code="DOMESTIC")) == (
        "Set the invoice's tax treatment to an export treatment before drafting the e-way bill."
    )
    assert EWB_NOT_EXPORT.endswith("e-way bill.")
    assert _problem(invoice(lines=(line(1), line(2, unit="BX")))) == (
        "The unit BX on line 2 has no GST unit code (UQC)."
    )
    assert NO_UQC.format(unit="BX", position=2) == _problem(
        invoice(lines=(line(1), line(2, unit="BX")))
    )
    no_gstin = seller(tax_ids=(GovFileTaxId(type="PAN", value="ABCDE1234F"),))
    assert _problem(invoice(seller=no_gstin)) == "The seller has no GSTIN."
    assert NO_SELLER_GSTIN == "The seller has no GSTIN."
    # One problem per record, for that record only.
    bad = invoice("EXP/26-27/0100", transport=transport(to_region="DE-HH"))
    [problem] = check_ewaybill((invoice(), bad))
    assert problem.record_id == bad.record_id


def test_ac5_more_problems() -> None:
    sez = foreign_buyer(country="IN")
    assert _problem(invoice(buyer=sez)) == EWB_SEZ_BUYER
    assert _problem(invoice(fx_rate=None)) == EWB_NO_INR_RATE
    assert _problem(invoice("EXP 26.27")) == EWB_BAD_DOC_NO.format(ref="EXP 26.27")
    assert _problem(invoice(transport=transport(distance_km=4001))) == EWB_TOO_FAR.format(km=4001)
    assert _problem(invoice(transport=transport(distance_km=4000))) is None
    assert _problem(invoice(transport=transport(vehicle_number="12-34"))) == (
        EWB_BAD_VEHICLE.format(vehicle="1234")
    )
    assert _problem(invoice(lines=(line(1, hs_code="291411"),))) == EWB_BAD_HSN.format(
        code="291411", position=1
    )


@pytest.mark.parametrize(
    "vehicle",
    ["KA12KA1234", "KA12K1234", "KA121234", "KAR1234", "KA123K1234", "KA12KAR1234", "DF123456",
     "TM1234567", "BP12345"],
)  # fmt: skip
def test_vehicle_formats_the_portal_lists(vehicle: str) -> None:
    assert _problem(invoice(transport=transport(vehicle_number=vehicle))) is None


# ---------------------------------------------------------------- AC6


def test_ac6_kind_to_verify() -> None:
    kind = EWAYBILL_JSON
    assert kind in GOV_FILE_KINDS
    assert get_pack("IN").gov_file_kind("IN_EWAYBILL_JSON") is kind
    assert (kind.direction, kind.record_type, kind.format) == (
        GovFileDirection.EXPORT_FILE,
        GovFileRecordType.INVOICE,
        GovFileFormat.JSON,
    )
    assert kind.schema_version == "1.0.0621"
    assert kind.build is build_ewaybill
    assert kind.check is check_ewaybill
    assert set(kind.required_fields) >= {
        "issue_date", "tax_treatment_code", "seller.tax_ids", "seller.address.postal_code",
        "lines", "lines[].hs_code", "lines[].quantity", "lines[].unit", "lines[].amount",
        "transport.to_postal_code", "transport.to_region", "transport.distance_km",
        "lines[].tax_rate_pct",
    }  # fmt: skip
    assert kind.status is FactStatus.TO_VERIFY
    assert kind.provenance.sources
    assert all(s.startswith("https://docs.ewaybillgst.gov.in/") for s in kind.provenance.sources)
    keys = {key for key, _ in get_pack("IN").keyed_facts()}
    assert "gov_file:IN_EWAYBILL_JSON" in keys

    register = vr.load_register()
    anchored = {a.data for item in register.items for a in item.anchors if a.data is not None}
    assert "pack:IN:gov_file:IN_EWAYBILL_JSON" in anchored
    ids = {item.id for item in register.items}
    assert {"IN-EWB-FILE", "IN-EWB-STATES", "IN-EWB-DISTANCE-ZERO"} <= ids
    _, result, _ = vr.build()
    unregistered = [o for o in result.unregistered if o.path == "app/packs/in_/gov_files.py"]
    assert unregistered == []


def test_unicode_and_quotes() -> None:
    odd = invoice(buyer=foreign_buyer(name='Müller "Synthetic" AG'))
    [bill] = bills(odd)
    assert bill["toTrdName"] == "Müller 'Synthetic' AG"
    assert "Müller".encode() in build_ewaybill((odd,), ON)


def test_document_numbers_the_portal_takes() -> None:
    for ref in ("EXP/26-27/0098", "1", "a-1/2"):
        assert check_ewaybill((replace(invoice(), ref=ref),)) == ()
