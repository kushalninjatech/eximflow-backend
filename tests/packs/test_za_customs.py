"""South African declaration schemas and customs value (#166): MRN and district office shapes, the
customs client number, the CPC, ports, the tariff heading with its check digit (shape only: SARS
publishes no algorithm), whole-rand customs values, release (CN1) and exit events, and import VAT
on the added tax value (customs value + 10 % + duty, none for BELN goods). Numbers are synthetic;
tariff headings and check digits are copied from Schedule 1 Part 1."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.base import DeclarationType
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    IssueSeverity,
    LineInput,
    declaration_type,
    schema_for,
    validate_declaration,
)
from app.packs.facts import CUSTOMS_VALUE, FactStatus, ValueBasis, levy_base
from app.packs.registry import get_pack
from app.packs.za import customs as za_customs
from app.packs.za.facts import CUSTOMS_VALUE_RULES
from tests.packs.pack_contents import problems

ZA = get_pack("ZA")
ROOT = Path(__file__).resolve().parents[2]
CLIENT = "12345678"  # synthetic 8-digit customs client number
ACETONE = "2914.11.00 1"  # Schedule 1 Part 1: 2914.11, CD 1


def _type(code: str) -> DeclarationType:
    dtype = declaration_type(ZA, code)
    assert dtype is not None
    return dtype


EXPORT = _type("EXPORT_DECLARATION")
IMPORT = _type("IMPORT_DECLARATION")


def _line(tariff_code: str | None = "29141100", line_no: int = 1, **data: Any) -> LineInput:
    fields: dict[str, Any] = {
        "tariff_heading": ACETONE,
        "statistical_unit": "kg",
        "customs_value": "350000",
        **data,
    }
    return LineInput(line_no, "Acetone 99.5% min, 160 kg drums", tariff_code, Decimal("20000"),
                     "KGM", Decimal("20000.00"), {k: v for k, v in fields.items() if v is not None})  # fmt: skip


def _declaration(direction: TradeDirection, *lines: LineInput, **data: Any) -> DeclarationInput:
    port = "port_of_exit" if direction is TradeDirection.EXPORT else "port_of_entry"
    fields: dict[str, Any] = {
        "customs_client_number": CLIENT,
        "customs_procedure_code": "H 60-00" if direction is TradeDirection.EXPORT else "A 11-00",
        port: "DBN",
        **data,
    }
    return DeclarationInput(
        direction=direction,
        number="DBN202611270123456",
        declaration_date=date(2026, 11, 27),
        customs_office="DBN",
        value_basis="FOB",
        currency="USD",
        value=Decimal("20000.00"),
        exchange_rate=Decimal("17.50"),
        base_value=Decimal("350000.00"),
        base_currency="ZAR",
        data={k: v for k, v in fields.items() if v is not None},
        lines=lines or (_line(),),
    )


def _issues(dtype: DeclarationType, d: DeclarationInput) -> list[DeclarationIssue]:
    issues, _, _ = validate_declaration(ZA, dtype, d)
    return list(issues)


def _codes(dtype: DeclarationType, d: DeclarationInput) -> list[tuple[str, str]]:
    return [(i.field, i.code) for i in _issues(dtype, d)]


# ---------------------------------------------------------------------------------------------
# Wiring


def test_za_declaration_types_keep_their_codes_and_get_schemas() -> None:
    assert EXPORT.direction is TradeDirection.EXPORT
    assert IMPORT.direction is TradeDirection.IMPORT
    assert schema_for(EXPORT) is za_customs.EXPORT_DECLARATION
    assert schema_for(IMPORT) is za_customs.IMPORT_DECLARATION
    for schema in (za_customs.EXPORT_DECLARATION, za_customs.IMPORT_DECLARATION):
        assert schema.value_basis == "FOB"
        assert {"customs_client_number", "customs_procedure_code"} <= {f.key for f in schema.fields}
        assert {"tariff_heading", "statistical_unit", "customs_value"} <= {
            f.key for f in schema.line_fields
        }
    assert "port_of_exit" in {f.key for f in za_customs.EXPORT_DECLARATION.fields}
    assert "port_of_entry" in {f.key for f in za_customs.IMPORT_DECLARATION.fields}


@pytest.mark.parametrize("direction", list(TradeDirection))
def test_a_complete_declaration_validates_and_normalises(direction: TradeDirection) -> None:
    dtype = EXPORT if direction is TradeDirection.EXPORT else IMPORT
    d = _declaration(direction, _line(), customs_procedure_code="h6000" if direction is
                     TradeDirection.EXPORT else "a 11 00")  # fmt: skip
    issues, data, lines = validate_declaration(ZA, dtype, d)
    assert issues == ()
    assert data["customs_client_number"] == CLIENT
    expected_cpc = "H 60-00" if direction is TradeDirection.EXPORT else "A 11-00"
    assert data["customs_procedure_code"] == expected_cpc
    assert lines[0] == {
        "tariff_heading": "291411001",
        "statistical_unit": "KG",
        "customs_value": "350000",
    }


# ---------------------------------------------------------------------------------------------
# AC1: the tariff heading and its check digit


def test_ac1_tariff_check_digit() -> None:
    # SARS publishes no algorithm for the CD column (register item ZA-TARIFF-CHECK-DIGIT stays
    # open), so the check digit is validated on shape only: 8 digits + 1 check digit.
    for heading in ("2914.11.00 1", "2914.11.00-1", "291411001", "0101.21.00.1"):
        _, problem = za_customs.normalise_tariff_heading(heading)
        assert problem is None, heading
    assert za_customs.normalise_tariff_heading("2914.11.00 1") == ("291411001", None)
    # The published check digit and a different one both pass: the digit itself isn't checked.
    right = _declaration(TradeDirection.EXPORT, _line(tariff_heading="2914.11.00 1"))
    other = _declaration(TradeDirection.EXPORT, _line(tariff_heading="2914.11.00 9"))
    assert _issues(EXPORT, right) == []
    assert _issues(EXPORT, other) == []

    # The shape is enforced: no check digit, too many digits, letters, a chapter that isn't one.
    for heading in ("2914.11.00", "2914.11.00 12", "2914.11.0A 1", "0014.11.00 1", "7714.11.00 1"):
        d = _declaration(TradeDirection.IMPORT, _line(tariff_heading=heading))
        assert _codes(IMPORT, d) == [("lines.1.data.tariff_heading", "field_invalid")], heading

    # The heading names the line's tariff code (8 digits, or 9 with the check digit).
    assert _issues(IMPORT, _declaration(TradeDirection.IMPORT, _line("291411001"))) == []
    mismatch = _declaration(TradeDirection.IMPORT, _line("29141200"))
    assert _codes(IMPORT, mismatch) == [("lines.1.data.tariff_heading", "tariff_heading_mismatch")]
    nine = _declaration(TradeDirection.IMPORT, _line("291411008"))
    assert _codes(IMPORT, nine) == [("lines.1.data.tariff_heading", "tariff_heading_mismatch")]
    # Same subheading, different check digit: the message names the check digit.
    assert "check digit" in _issues(IMPORT, nine)[0].message
    assert "check digit" not in _issues(IMPORT, mismatch)[0].message

    # The pack's tariff takes the 8-digit code and the 9-digit code with its check digit.
    assert ZA.validate_tariff_code("2914.11.00").ok
    assert ZA.validate_tariff_code("291411001").ok
    assert not ZA.validate_tariff_code("2914110012").ok

    # The register keeps the check digit open, and this module's note has its own entry.
    register = yaml.safe_load((ROOT / "docs/reference/verify_register.yaml").read_text())
    ids = {item["id"] for item in register["items"]}
    assert {"ZA-TARIFF-CHECK-DIGIT", "ZA-TARIFF-HEADING-FIELD"} <= ids


# ---------------------------------------------------------------------------------------------
# Other fields and rules


@pytest.mark.parametrize(
    ("data", "path"),
    [
        ({"customs_client_number": "1234567"}, "data.customs_client_number"),
        ({"customs_client_number": "70707070"}, "data.customs_client_number"),
        ({"customs_procedure_code": "Z 60-00"}, "data.customs_procedure_code"),
        ({"customs_procedure_code": "H 6-00"}, "data.customs_procedure_code"),
        ({"port_of_exit": "DURBAN"}, "data.port_of_exit"),
    ],
)
def test_header_fields_are_refused_in_the_wrong_shape(data: dict[str, Any], path: str) -> None:
    d = _declaration(TradeDirection.EXPORT, **data)
    assert _codes(EXPORT, d) == [(path, "field_invalid")]


def test_port_of_entry_is_an_office_code_and_unknown_fields_are_refused() -> None:
    bad = _declaration(TradeDirection.IMPORT, port_of_entry="D-BN-X")
    assert _codes(IMPORT, bad) == [("data.port_of_entry", "field_invalid")]
    assert _issues(IMPORT, _declaration(TradeDirection.IMPORT, port_of_entry="jnb")) == []
    # An import declaration has no port of exit.
    wrong = _declaration(TradeDirection.IMPORT, port_of_exit="DBN")
    assert ("data.port_of_exit", "field_unknown") in _codes(IMPORT, wrong)


def test_the_client_number_is_optional_for_an_unregistered_trader() -> None:
    d = _declaration(TradeDirection.IMPORT, customs_client_number=None)
    assert _issues(IMPORT, d) == []


def test_mrn_shape_warns_and_the_district_office_is_three_characters() -> None:
    base = _declaration(TradeDirection.EXPORT)
    unusual = DeclarationInput(
        direction=base.direction,
        number="EXP-0001",
        declaration_date=base.declaration_date,
        customs_office="DBN",
        base_currency="ZAR",
        data=base.data,
        lines=base.lines,
    )
    issues = _issues(EXPORT, unusual)
    assert [(i.code, i.severity) for i in issues] == [("number_unusual", IssueSeverity.WARNING)]
    no_office = DeclarationInput(
        direction=base.direction,
        number="DBN202611270123456",
        declaration_date=base.declaration_date,
        base_currency="ZAR",
        data=base.data,
        lines=base.lines,
    )
    assert _codes(EXPORT, no_office) == [("customs_office", "office_required")]
    long_office = DeclarationInput(
        direction=base.direction,
        number="DBN202611270123456",
        declaration_date=base.declaration_date,
        customs_office="DURB",
        base_currency="ZAR",
        data=base.data,
        lines=base.lines,
    )
    assert _codes(EXPORT, long_office) == [("customs_office", "office_format")]


@pytest.mark.parametrize("value", ["350000.50", "0", "0.40"])
def test_the_line_customs_value_is_whole_rand_at_least_one(value: str) -> None:
    d = _declaration(TradeDirection.IMPORT, _line(customs_value=value))
    assert _codes(IMPORT, d) == [("lines.1.data.customs_value", "customs_value_whole_rand")]


def test_the_statistical_unit_is_a_two_character_code() -> None:
    d = _declaration(TradeDirection.IMPORT, _line(statistical_unit="kgs"))
    assert _codes(IMPORT, d) == [("lines.1.data.statistical_unit", "field_invalid")]


# ---------------------------------------------------------------------------------------------
# AC2: release and exit


def test_ac2_release_and_exit_events() -> None:
    export = za_customs.EXPORT_DECLARATION
    released = export.event("released")
    assert released is not None
    assert (released.effect, released.ref_required) == (CustomsEffect.CLEARED, True)
    assert "CN1" in released.name
    exited = export.event("exited")
    assert exited is not None
    assert exited.effect is CustomsEffect.EXITED
    assert not exited.ref_required
    amendment = export.event("amendment")
    assert amendment is not None
    assert amendment.effect is CustomsEffect.AMENDED

    imported = za_customs.IMPORT_DECLARATION
    import_release = imported.event("RELEASED")
    assert import_release is not None
    assert (import_release.effect, import_release.ref_required) == (CustomsEffect.CLEARED, True)
    assert imported.event("exited") is None  # imports don't leave the country
    # Only one event of each kind clears or exits a declaration.
    for schema in (export, imported):
        effects = [e.effect for e in schema.events]
        assert effects.count(CustomsEffect.CLEARED) == 1
        assert effects.count(CustomsEffect.EXITED) <= 1


# ---------------------------------------------------------------------------------------------
# AC3: customs value and import VAT on the added tax value


def _vat_base(customs_value: str, duty: str, origin: str | None, export: str | None) -> Decimal:
    rule = ZA.customs_value_on(date(2026, 12, 5))
    assert rule is not None
    vat = next(lv for lv in rule.levies if lv.code == "IMPORT_VAT")
    return levy_base(
        vat,
        customs_value=Decimal(customs_value),
        earlier={"CUSTOMS_DUTY": Decimal(duty)},
        origin=origin,
        export_country=export,
    )


def test_ac3_atv_uplift_and_vat() -> None:
    assert ZA.customs_value == CUSTOMS_VALUE_RULES
    rule = ZA.customs_value_on(date(2026, 12, 5))
    assert rule is not None
    assert rule.basis is ValueBasis.FOB
    levies = {lv.code: lv for lv in rule.levies}
    assert {"CUSTOMS_DUTY", "IMPORT_VAT"} <= set(levies)
    duty, vat = levies["CUSTOMS_DUTY"], levies["IMPORT_VAT"]
    assert (duty.base, duty.rate) == ((CUSTOMS_VALUE,), None)  # the tariff line's rate
    assert vat.base == (CUSTOMS_VALUE, "CUSTOMS_DUTY")
    assert (vat.rate, vat.base_uplift) == (Decimal(15), Decimal(10))
    assert set(vat.uplift_exempt_origins) == {"BW", "LS", "NA", "SZ"}
    assert vat.uplift_exempt_when == "origin_and_export"

    # Ticket §7: 100,000 + 10 % + duty 5,000 = ATV 115,000; VAT 17,250.
    atv = _vat_base("100000", "5000", "CN", "CN")
    assert atv == Decimal("115000")
    assert atv * vat.rate / 100 == Decimal("17250")
    # SARS CE-G06 example 1 (origin India): R1,000 + R100 + duty R50 = R1,150; VAT R172.50.
    assert _vat_base("1000", "50", "IN", "IN") * vat.rate / 100 == Decimal("172.50")
    # Example 2: origin and export BELN, no uplift: R1,000 -> VAT R150.
    assert _vat_base("1000", "0", "BW", "BW") * vat.rate / 100 == Decimal("150")
    # Origin outside BELN, imported through Botswana: uplifted.
    assert _vat_base("1000", "0", "ZM", "BW") == Decimal("1100")
    # BELN origin imported from elsewhere, or an unknown origin: uplifted.
    assert _vat_base("1000", "0", "NA", "DE") == Decimal("1100")
    assert _vat_base("1000", "0", None, None) == Decimal("1100")

    # Every fact is to verify, cites an https source and its access date, and names the expert.
    for fact in (rule, duty, vat):
        assert fact.status is FactStatus.TO_VERIFY
        assert any(s.startswith("https://www.sars.gov.za/") for s in fact.provenance.sources)
        assert any("accessed 2026-12-05" in s for s in fact.provenance.sources)
        assert fact.provenance.verify
        assert "South Africa" in fact.provenance.verify
    assert "10%" in " ".join(rule.notes)


def test_customs_provenance_cites_sources_with_access_dates() -> None:
    assert za_customs.PROVENANCE
    for name, p in za_customs.PROVENANCE.items():
        assert p.status is FactStatus.TO_VERIFY, name
        assert any(s.startswith("https://www.sars.gov.za/") for s in p.sources), name
        assert any("accessed 2026-12-05" in s for s in p.sources), name
        assert p.verify, name
        assert p.verify.startswith("Customs broker, South Africa"), name


# ---------------------------------------------------------------------------------------------
# AC4: the pack stays clean


def test_ac4_za_contents_clean() -> None:
    assert problems(ZA) == []
    register = yaml.safe_load((ROOT / "docs/reference/verify_register.yaml").read_text())
    anchors = {
        a.get("data")
        for item in register["items"]
        if item["country"] == "ZA"
        for a in item.get("anchors", ())
    }
    assert {
        "pack:ZA:customs_value",
        "pack:ZA:customs_value:levy:CUSTOMS_DUTY",
        "pack:ZA:customs_value:levy:IMPORT_VAT",
    } <= anchors
