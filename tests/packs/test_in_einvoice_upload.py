"""India IRP e-invoice upload file (#677): `IN_EINVOICE_JSON` for exports and SEZ supplies.

The schema fixture `tests/fixtures/in_einvoice/irp-schema-v1.03.json` is the JSON schema published
on https://einv-apisandbox.nic.in/version1.03/generate-irn.html (read 2026-12-11; trailing commas
of the page's listing removed so it parses). Field widths and rules not in it come from
https://einvoice1.gst.gov.in/Documents/EINVOICE_SCHEMA.xlsx (V 1.3.1, read 2026-12-11). The
validator below walks the schema's `required` / `type` / `minLength` / `maxLength` / `pattern` /
`enum` / `minimum` / `maximum` keys (no `jsonschema` import).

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
    GovFileDeclaration,
    GovFileDirection,
    GovFileFormat,
    GovFileInput,
    GovFileLine,
    GovFileParty,
    GovFileRecordType,
    GovFileTaxId,
)
from app.packs.in_.gov_files import (
    BAD_DOC_NO,
    BAD_HSN,
    BAD_SELLER_PIN,
    EINVOICE_JSON,
    GOV_FILE_KINDS,
    NEGATIVE,
    NO_INR_RATE,
    NO_RATE,
    NO_SELLER_GSTIN,
    NO_SEZ_GSTIN,
    NO_UQC,
    NOT_EXPORT,
    RATE_NOT_ALLOWED,
    REC20_TO_UQC,
    TOO_SHORT,
    build_einvoice,
    check_einvoice,
)
from app.packs.registry import get_pack
from scripts import verify_report as vr
from tests.packs.synth import gstin

SCHEMA = Path(__file__).resolve().parents[1] / "fixtures" / "in_einvoice" / "irp-schema-v1.03.json"
SELLER_GSTIN = gstin(random.Random(677), "27")
SEZ_GSTIN = gstin(random.Random(6770), "24")
ON = date(2026, 12, 11)
FX = Decimal("83.2150")


# ---------------------------------------------------------------- builders


def seller(**kw: Any) -> GovFileParty:
    base: dict[str, Any] = {
        "name": "Synthetic Solvents Private Limited",
        "country": "IN",
        "address": GovFileAddress(
            line1="Plot 7, MIDC Bhosari", city="Pune", postal_code="411026", country="IN"
        ),
        "tax_ids": (GovFileTaxId(type="GSTIN", value=SELLER_GSTIN),),
    }
    return GovFileParty(**{**base, **kw})


def foreign_buyer(**kw: Any) -> GovFileParty:
    base: dict[str, Any] = {
        "name": "Rhein Chemie Synthetic GmbH",
        "country": "DE",
        "address": GovFileAddress(
            line1="Industriestrasse 1", city="Koeln", postal_code="50667", country="DE"
        ),
        "tax_ids": (GovFileTaxId(type="VAT", value="DE987654328"),),
    }
    return GovFileParty(**{**base, **kw})


def sez_buyer(**kw: Any) -> GovFileParty:
    base: dict[str, Any] = {
        "name": "Kandla Synthetic SEZ Unit LLP",
        "country": "IN",
        "address": GovFileAddress(
            line1="Sector 4, Synthetic SEZ", city="Gandhidham", postal_code="370230", country="IN"
        ),
        "tax_ids": (GovFileTaxId(type="GSTIN", value=SEZ_GSTIN),),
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
        hs_code="2914.11",
        quantity=Decimal("10"),
        unit="PCS",
        unit_value=Decimal("3.0000"),
        amount=Decimal("30.00"),
        tax_rate_pct=Decimal("12"),
    ),
)


def invoice(ref: str = "EXP/26-27/0098", **kw: Any) -> GovFileInput:
    base: dict[str, Any] = {
        "record_id": uuid.uuid5(uuid.NAMESPACE_URL, f"inv-{ref}"),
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
        "transport": None,
        "entity_country": "IN",
        "fx_rate": FX,
        "fx_base_currency": "INR",
    }
    return GovFileInput(**{**base, **kw})


def documents(*inputs: GovFileInput) -> list[dict[str, Any]]:
    raw = build_einvoice(tuple(inputs), ON)
    parsed = json.loads(raw.decode("utf-8"), parse_float=Decimal)
    assert isinstance(parsed, list)
    for doc in parsed:
        validate(doc)
    return parsed


# ---------------------------------------------------------------- the schema walker


def _schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(SCHEMA.read_text(encoding="utf-8"), parse_float=Decimal)
    return loaded


_META = frozenset({"$schema", "Title", "Description", "required"})


def _check(value: Any, rule: Any, path: str) -> None:
    if isinstance(rule, list):  # `ItemList: [{item schema}]`
        assert isinstance(value, list), path
        assert value, path
        for n, item in enumerate(value):
            _check(item, rule[0], f"{path}[{n}]")
        return
    kind = str(rule.get("type", "")).strip().lower()
    if kind == "object":
        assert isinstance(value, dict), path
        props = rule.get("properties", {})
        for key in rule.get("required", []):
            assert key in value, f"{path}.{key} is required"
        for key, item in value.items():
            assert key in props, f"{path}.{key} isn't in the schema"
            _check(item, props[key], f"{path}.{key}")
    elif kind == "string":
        assert isinstance(value, str), path
        assert rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 10**6), path
        if "pattern" in rule:
            assert re.search(rule["pattern"], value), f"{path}={value!r} vs {rule['pattern']}"
        if "enum" in rule:
            assert value in rule["enum"], path
    elif kind == "number":
        assert isinstance(value, int | Decimal), path
        assert not isinstance(value, bool), path
        assert not isinstance(value, float), path
        if "minimum" in rule:
            assert value >= Decimal(str(rule["minimum"])), path
        if "maximum" in rule:
            assert value <= Decimal(str(rule["maximum"])), path
    else:
        raise AssertionError(f"{path}: schema type {kind!r} not handled")


def validate(document: dict[str, Any]) -> None:
    schema = _schema()
    for key in schema["required"]:
        assert key in document, f"{key} is required"
    for key, value in document.items():
        assert key in schema, f"{key} isn't in the schema"
        assert key not in _META, key
        _check(value, schema[key], key)
    # [S4] widths: amounts 2 decimals, Qty / UnitPrice / GstRt 3.
    for item in document["ItemList"]:
        for key in ("TotAmt", "AssAmt", "IgstAmt", "CgstAmt", "SgstAmt", "TotItemVal"):
            assert _places(item[key]) <= 2, key
        for key in ("Qty", "UnitPrice", "GstRt"):
            assert _places(item[key]) <= 3, key
    for value in document["ValDtls"].values():
        assert _places(value) <= 2


def _places(value: int | Decimal) -> int:
    if isinstance(value, int):
        return 0
    exponent = value.as_tuple().exponent
    assert isinstance(exponent, int)
    return max(0, -exponent)


# ---------------------------------------------------------------- AC1


def test_ac1_expwop() -> None:
    first, second = documents(invoice(), invoice("EXP/26-27/0099"))
    assert first == {
        "Version": "1.1",
        "TranDtls": {"TaxSch": "GST", "SupTyp": "EXPWOP"},
        "DocDtls": {"Typ": "INV", "No": "EXP/26-27/0098", "Dt": "09/12/2026"},
        "SellerDtls": {
            "Gstin": SELLER_GSTIN,
            "LglNm": "Synthetic Solvents Private Limited",
            "Addr1": "Plot 7, MIDC Bhosari",
            "Loc": "Pune",
            "Pin": 411026,
            "Stcd": SELLER_GSTIN[:2],
        },
        "BuyerDtls": {
            "Gstin": "URP",
            "LglNm": "Rhein Chemie Synthetic GmbH",
            "Pos": "96",
            "Addr1": "Industriestrasse 1",
            "Loc": "Koeln",
            "Pin": 999999,
            "Stcd": "96",
        },
        "ItemList": [
            {
                "SlNo": "1",
                "PrdDesc": "Acetone 99.5% min, 160 kg drums",
                "IsServc": "N",
                "HsnCd": "29141100",
                "Qty": 1000,
                "Unit": "KGS",
                "UnitPrice": Decimal("1036.027"),  # 12.45 x 83.215 = 1036.02675
                "TotAmt": Decimal("1036026.75"),
                "AssAmt": Decimal("1036026.75"),
                "GstRt": 18,
                "IgstAmt": 0,
                "CgstAmt": 0,
                "SgstAmt": 0,
                "TotItemVal": Decimal("1036026.75"),
            },
            {
                "SlNo": "2",
                "PrdDesc": "Synthetic sample drum",
                "IsServc": "N",
                "HsnCd": "291411",
                "Qty": 10,
                "Unit": "PCS",
                "UnitPrice": Decimal("249.645"),
                "TotAmt": Decimal("2496.45"),
                "AssAmt": Decimal("2496.45"),
                "GstRt": 12,
                "IgstAmt": 0,
                "CgstAmt": 0,
                "SgstAmt": 0,
                "TotItemVal": Decimal("2496.45"),
            },
        ],
        "ValDtls": {
            "AssVal": Decimal("1038523.2"),
            "CgstVal": 0,
            "SgstVal": 0,
            "IgstVal": 0,
            "TotInvVal": Decimal("1038523.2"),
            "TotInvValFc": 12480,
        },
        "ExpDtls": {"ForCur": "USD", "CntCode": "DE"},
    }
    # Two invoices, two documents, in input order.
    assert second["DocDtls"]["No"] == "EXP/26-27/0099"
    assert check_einvoice((invoice(), invoice("EXP/26-27/0099"))) == ()


def test_ac1_export_details_and_edge_cases() -> None:
    declared = invoice(
        declaration=GovFileDeclaration(
            type_code="SB", number="1234567", date=date(2026, 12, 10), customs_office="INNSA1"
        )
    )
    [doc] = documents(declared)
    assert doc["ExpDtls"] == {
        "ShipBNo": "1234567",
        "ShipBDt": "10/12/2026",
        "Port": "INNSA1",
        "ForCur": "USD",
        "CntCode": "DE",
    }
    # An INR invoice: no conversion and no foreign-currency total or currency.
    inr = invoice(currency="INR", fx_rate=None, fx_base_currency=None, lines=(line(1),))
    [doc] = documents(inr)
    assert doc["ItemList"][0]["AssAmt"] == Decimal("12450")
    assert doc["ItemList"][0]["UnitPrice"] == Decimal("12.45")
    assert "TotInvValFc" not in doc["ValDtls"]
    assert doc["ExpDtls"] == {"CntCode": "DE"}
    # A quantity finer than the schema's 3 decimals rounds half up.
    fine = invoice(lines=(line(1, quantity=Decimal("1000.0005")),))
    [doc] = documents(fine)
    assert doc["ItemList"][0]["Qty"] == Decimal("1000.001")
    # A 0% rate is written as 0 ([S4] sample JSON carries GstRt 0).
    [doc] = documents(invoice(lines=(line(1, tax_rate_pct=Decimal("0")),)))
    assert doc["ItemList"][0]["GstRt"] == 0


# ---------------------------------------------------------------- AC2


def test_ac2_expwp_and_sez() -> None:
    [paid] = documents(invoice(tax_treatment_code="EXPORT_IGST_PAID"))
    assert paid["TranDtls"]["SupTyp"] == "EXPWP"
    items = paid["ItemList"]
    # 1036026.75 x 18% = 186484.815 -> 186484.82; 2496.45 x 12% = 299.574 -> 299.57.
    assert [i["IgstAmt"] for i in items] == [Decimal("186484.82"), Decimal("299.57")]
    assert [i["TotItemVal"] for i in items] == [Decimal("1222511.57"), Decimal("2796.02")]
    assert [(i["CgstAmt"], i["SgstAmt"]) for i in items] == [(0, 0), (0, 0)]
    assert paid["ValDtls"] == {
        "AssVal": Decimal("1038523.2"),
        "CgstVal": 0,
        "SgstVal": 0,
        "IgstVal": Decimal("186784.39"),
        "TotInvVal": Decimal("1225307.59"),
        "TotInvValFc": 12480,
    }
    assert paid["BuyerDtls"]["Gstin"] == "URP"
    assert "ExpDtls" in paid

    sez_lut, sez_paid = documents(
        invoice("SEZ/1", buyer=sez_buyer()),
        invoice("SEZ/2", buyer=sez_buyer(), tax_treatment_code="EXPORT_IGST_PAID"),
    )
    assert sez_lut["TranDtls"]["SupTyp"] == "SEZWOP"
    assert sez_paid["TranDtls"]["SupTyp"] == "SEZWP"
    for doc in (sez_lut, sez_paid):
        assert doc["BuyerDtls"] == {
            "Gstin": SEZ_GSTIN,
            "LglNm": "Kandla Synthetic SEZ Unit LLP",
            "Pos": "24",
            "Addr1": "Sector 4, Synthetic SEZ",
            "Loc": "Gandhidham",
            "Pin": 370230,
            "Stcd": "24",
        }
        assert "ExpDtls" not in doc
    assert [i["IgstAmt"] for i in sez_lut["ItemList"]] == [0, 0]
    assert sez_paid["ValDtls"]["IgstVal"] == Decimal("186784.39")


# ---------------------------------------------------------------- AC3


def test_ac3_check_problems() -> None:
    good = invoice()
    cases: list[tuple[GovFileInput, str]] = [
        (
            invoice("A1", lines=(line(1), line(2, tax_rate_pct=None))),
            NO_RATE.format(position=2),
        ),
        (
            invoice("A2", lines=(line(1, tax_rate_pct=Decimal("0.5")),)),
            RATE_NOT_ALLOWED.format(rate="0.5", position=1),
        ),
        (
            invoice("A3", lines=(line(1, tax_rate_pct=Decimal("5.1234")),)),
            RATE_NOT_ALLOWED.format(rate="5.1234", position=1),
        ),
        (invoice("A4", tax_treatment_code="DOMESTIC"), NOT_EXPORT),
        (invoice("A5", fx_rate=None, fx_base_currency=None), NO_INR_RATE),
        (invoice("A6", fx_base_currency="EUR"), NO_INR_RATE),
        (
            invoice("A7", lines=(line(1, unit="LBR"),)),
            NO_UQC.format(unit="LBR", position=1),
        ),
        (invoice("A8", seller=seller(tax_ids=())), NO_SELLER_GSTIN),
        (invoice("A9", buyer=sez_buyer(tax_ids=())), NO_SEZ_GSTIN),
        (invoice("exp/1"), BAD_DOC_NO.format(ref="exp/1")),
        (invoice("0EXP1"), BAD_DOC_NO.format(ref="0EXP1")),
        (invoice("EXP/26-27/00000099"), BAD_DOC_NO.format(ref="EXP/26-27/00000099")),
        (
            invoice("B1", lines=(line(1, hs_code="291"),)),
            BAD_HSN.format(code="291", position=1),
        ),
        (
            invoice(
                "B2",
                seller=seller(
                    address=GovFileAddress(line1="Plot 7", city="Pune", postal_code="4110")
                ),
            ),
            BAD_SELLER_PIN.format(pin="4110"),
        ),
        (
            invoice("B4", lines=(line(1), line(2, amount=Decimal("-30.00")))),
            NEGATIVE.format(position=2),
        ),
        (
            invoice("B3", buyer=foreign_buyer(name="AB")),
            TOO_SHORT.format(what="buyer's name", value="AB"),
        ),
    ]
    inputs = (good, *(c[0] for c in cases))
    problems = check_einvoice(inputs)
    assert [p.record_id for p in problems] == [c[0].record_id for c in cases]
    for (inp, message), problem in zip(cases, problems, strict=True):
        assert problem.message == message, inp.ref
        assert problem.missing == ()
    # One problem per record even when a record has several.
    worse = invoice("C1", seller=seller(tax_ids=()), tax_treatment_code="DOMESTIC")
    assert [p.message for p in check_einvoice((worse,))] == [NOT_EXPORT]


def test_ac3_exact_messages() -> None:
    assert NO_RATE.format(position=2) == (
        "Line 2 has no GST rate. Add it on the shipment or order line."
    )
    assert RATE_NOT_ALLOWED.format(rate="0.5", position=1) == (
        "The GST rate 0.5% on line 1 isn't one the IRP accepts."
    )
    assert NOT_EXPORT == (
        "Set the invoice's tax treatment to an export treatment before drafting the e-invoice."
    )
    assert NO_INR_RATE == "Book an INR exchange rate on the invoice before drafting the e-invoice."
    assert NO_UQC.format(unit="LBR", position=1) == (
        "The unit LBR on line 1 has no GST unit code (UQC)."
    )
    assert NO_SELLER_GSTIN == "The seller has no GSTIN."
    assert NO_SEZ_GSTIN == "The SEZ unit has no GSTIN. Add it to the buyer's tax ids."
    assert BAD_DOC_NO.format(ref="exp/1") == (
        "The invoice number exp/1 doesn't meet the IRP's document number rules."
    )


def test_uqc_table_targets_the_official_list() -> None:
    # [S6] https://einvoice1.gst.gov.in/Others/MasterCodes "UQC Codes", read 2026-12-11.
    official = {
        "BAG", "BAL", "BDL", "BKL", "BOU", "BOX", "BTL", "BUN", "CAN", "CBM", "CCM", "CMS",
        "CTN", "DOZ", "DRM", "GGK", "GMS", "GRS", "GYD", "KGS", "KLR", "KME", "LTR", "MLT",
        "MTR", "MTS", "NOS", "OTH", "PAC", "PCS", "PRS", "QTL", "ROL", "SET", "SQF", "SQM",
        "SQY", "TBS", "TGM", "THD", "TON", "TUB", "UGS", "UNT", "YDS",
    }  # fmt: skip
    assert set(REC20_TO_UQC.values()) <= official
    assert "OTH" not in REC20_TO_UQC.values()


# ---------------------------------------------------------------- AC5


def test_ac5_kind_to_verify() -> None:
    kind = EINVOICE_JSON
    assert kind in GOV_FILE_KINDS
    assert get_pack("IN").gov_file_kind("IN_EINVOICE_JSON") is kind
    assert (kind.direction, kind.record_type, kind.format) == (
        GovFileDirection.EXPORT_FILE,
        GovFileRecordType.INVOICE,
        GovFileFormat.JSON,
    )
    assert kind.schema_version == "1.1"
    assert kind.build is build_einvoice
    assert kind.check is check_einvoice
    assert set(kind.required_fields) >= {
        "issue_date", "tax_treatment_code", "seller.tax_ids", "seller.address.line1",
        "seller.address.postal_code", "buyer.name", "buyer.country", "lines",
        "lines[].hs_code", "lines[].quantity", "lines[].unit", "lines[].unit_value",
        "lines[].amount", "lines[].tax_rate_pct",
    }  # fmt: skip
    assert kind.status is FactStatus.TO_VERIFY
    assert kind.provenance.sources
    assert all(
        s.startswith(
            (
                "https://einvoice1.gst.gov.in/",
                "https://einv-apisandbox.nic.in/",
                "https://www.gstcouncil.gov.in/",
            )
        )
        for s in kind.provenance.sources
    )
    keys = {key for key, _ in get_pack("IN").keyed_facts()}
    assert "gov_file:IN_EINVOICE_JSON" in keys

    register = vr.load_register()
    anchored = {a.data for item in register.items for a in item.anchors if a.data is not None}
    assert "pack:IN:gov_file:IN_EINVOICE_JSON" in anchored
    ids = {item.id for item in register.items}
    assert {"IN-EINV-UPLOAD-FILE", "IN-EINV-UPLOAD-RATES"} <= ids
    # Every TODO(verify) in the module has an entry.
    _, result, _ = vr.build()
    unregistered = [o for o in result.unregistered if o.path == "app/packs/in_/gov_files.py"]
    assert unregistered == []


# ---------------------------------------------------------------- AC6


def test_ac6_deterministic() -> None:
    inputs = (invoice(), invoice("EXP/26-27/0099", tax_treatment_code="EXPORT_IGST_PAID"))
    first = build_einvoice(inputs, ON)
    assert first == build_einvoice(inputs, ON)
    assert first == build_einvoice(inputs, date(2027, 1, 1))  # the run date isn't written
    text = first.decode("utf-8")
    assert '"AssAmt":1036026.75' in text
    assert '"UnitPrice":1036.027' in text
    assert '"IgstAmt":186484.82' in text
    assert '"TotInvValFc":12480' in text
    assert '"GstRt":18,' in text
    assert "e+" not in text.lower()
    assert text.startswith('[{"Version":"1.1","TranDtls":{"TaxSch":"GST","SupTyp":"EXPWOP"}')

    def walk(value: Any) -> None:
        assert not isinstance(value, float)
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(json.loads(text, parse_float=Decimal))
    # Key order is the schema's, not sorted.
    doc = json.loads(text, object_pairs_hook=lambda pairs: [k for k, _ in pairs])[0]
    assert doc[:7] == [
        "Version", "TranDtls", "DocDtls", "SellerDtls", "BuyerDtls", "ItemList", "ValDtls",
    ]  # fmt: skip


def test_ac6_unicode_and_quotes() -> None:
    odd = invoice(buyer=foreign_buyer(name='Müller "Synthetic" AG'))
    [doc] = documents(odd)
    assert doc["BuyerDtls"]["LglNm"] == "Müller 'Synthetic' AG"
    assert "Müller".encode() in build_einvoice((odd,), ON)


@pytest.mark.parametrize("ref", ["EXP/26-27/0098", "1", "A-1/2"])
def test_document_numbers_the_irp_takes(ref: str) -> None:
    assert check_einvoice((replace(invoice(), ref=ref),)) == ()
