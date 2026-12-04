"""UAE export and import declaration schemas (#114): customs client code, 12-digit Integrated
Customs Tariff lines (8 digits in free zones), the exit certificate, the importer's TRN, and the CIF
customs value with duty then import VAT. All numbers are synthetic."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.ae import customs as ae_customs
from app.packs.ae.facts import CUSTOMS_VALUE_RULES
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
from app.packs.facts import CUSTOMS_VALUE, FactStatus, ValueBasis
from app.packs.registry import get_pack
from tests.packs.pack_contents import problems

AE = get_pack("AE")
TRN = "100123456700003"  # synthetic: 15 digits


def _type(code: str) -> DeclarationType:
    dtype = declaration_type(AE, code)
    assert dtype is not None
    return dtype


def _line(tariff_code: str | None, **data: Any) -> LineInput:
    return LineInput(1, "Acetone 99.5% min, 160 kg drums", tariff_code, Decimal("20000"), "KGM",
                     Decimal("20000.00"), data)  # fmt: skip


def _export(*lines: LineInput, **data: Any) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.EXPORT,
        number="1012345678901",
        declaration_date=date(2026, 12, 3),
        value_basis="FOB",
        currency="AED",
        value=Decimal("20000.00"),
        base_currency="AED",
        data={"customs_client_code": "AE-1234567", "exit_point": "Jebel Ali", **data},
        lines=lines or (_line("290000000000", net_mass_kg="20000"),),
    )


def _import(*lines: LineInput, **data: Any) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.IMPORT,
        number="2012345678901",
        declaration_date=date(2026, 12, 3),
        value_basis="CIF",
        currency="AED",
        value=Decimal("20000.00"),
        base_currency="AED",
        data={"customs_client_code": "AE-1234567", **data},
        lines=lines or (_line("290000000000", customs_value="20000.00"),),
    )


def _validate(code: str, d: DeclarationInput) -> list[DeclarationIssue]:
    issues, _, _ = validate_declaration(AE, _type(code), d)
    return list(issues)


def _errors(code: str, d: DeclarationInput) -> list[tuple[str, str]]:
    return [(i.field, i.code) for i in _validate(code, d) if i.severity is IssueSeverity.ERROR]


def _warnings(code: str, d: DeclarationInput) -> list[tuple[str, str]]:
    return [(i.field, i.code) for i in _validate(code, d) if i.severity is IssueSeverity.WARNING]


# --------------------------------------------------------------------------------- AC1


def test_ac1_export_client_code_and_digits() -> None:
    dtype = _type("EXPORT_DECLARATION")
    assert dtype.schema is ae_customs.EXPORT_DECLARATION
    assert schema_for(dtype).number_label == "Declaration number"
    # A valid export with a 12-digit line has no issue at all.
    assert _validate("EXPORT_DECLARATION", _export()) == []
    # The customs client code is required.
    assert ("data.customs_client_code", "field_required") in _errors(
        "EXPORT_DECLARATION", _export(customs_client_code=None)
    )
    assert ("data.customs_client_code", "field_required") in _errors(
        "EXPORT_DECLARATION", _export(customs_client_code="  ")
    )
    # The ticket's examples: 12 digits valid, 10 digits refused.
    assert _errors("EXPORT_DECLARATION", _export(_line("290000000000"))) == []
    assert _errors("EXPORT_DECLARATION", _export(_line("2900000000"))) == [
        ("lines.1.tariff_code", "tariff_code")
    ]


@pytest.mark.parametrize("code", ["EXPORT_DECLARATION", "IMPORT_DECLARATION"])
@pytest.mark.parametrize("digits", ["2900000000", "290000", "2900000000000", "29000000000"])
def test_ac1_lengths_other_than_8_or_12_are_refused(code: str, digits: str) -> None:
    build = _export if code == "EXPORT_DECLARATION" else _import
    for free_zone in (False, True):
        d = build(_line(digits), free_zone=free_zone)
        assert ("lines.1.tariff_code", "tariff_code") in _errors(code, d)


@pytest.mark.parametrize("code", ["EXPORT_DECLARATION", "IMPORT_DECLARATION"])
def test_ac1_eight_digits_are_accepted_in_a_free_zone(code: str) -> None:
    build = _export if code == "EXPORT_DECLARATION" else _import
    assert _validate(code, build(_line("29000000"), free_zone=True)) == []
    assert _validate(code, build(_line("2900.00.00"), free_zone=True)) == []


@pytest.mark.parametrize("code", ["EXPORT_DECLARATION", "IMPORT_DECLARATION"])
def test_ac1_eight_digits_outside_a_free_zone_warn_but_never_block(code: str) -> None:
    """Customs Notice 02/2026: 8-digit codes stay accepted on every declaration until further
    notice, so outside a free zone they warn (12 digits apply to GCC trade and imports)."""
    build = _export if code == "EXPORT_DECLARATION" else _import
    for flag in ({}, {"free_zone": False}):
        d = build(_line("29000000"), **flag)
        assert _errors(code, d) == []
        assert _warnings(code, d) == [("lines.1.tariff_code", "tariff_code_8_digits")]
    warning = next(i for i in _validate(code, build(_line("29000000"))))
    assert "12-digit" in warning.message
    assert "free-zone" in warning.message


def test_ac1_twelve_digits_never_warn_and_free_zone_takes_twelve_too() -> None:
    assert _validate("EXPORT_DECLARATION", _export(_line("290000000000"), free_zone=True)) == []
    assert _validate("IMPORT_DECLARATION", _import(_line("2900.00.00.0000"))) == []


def test_ac1_free_zone_must_be_yes_or_no() -> None:
    assert ("data.free_zone", "field_invalid") in _errors(
        "EXPORT_DECLARATION", _export(free_zone="yes")
    )


def test_ac1_each_8_digit_line_is_flagged_once() -> None:
    d = _export(
        LineInput(1, "Acetone", "290000000000"),
        LineInput(2, "Toluene", "29020000"),
        LineInput(3, "Xylene", "2902.41.00"),
        LineInput(4, "No code yet"),
    )
    assert _warnings("EXPORT_DECLARATION", d) == [
        ("lines.2.tariff_code", "tariff_code_8_digits"),
        ("lines.3.tariff_code", "tariff_code_8_digits"),
    ]


def test_ac1_export_fields_and_lines() -> None:
    schema = ae_customs.EXPORT_DECLARATION
    keys = {f.key: f for f in schema.fields}
    assert {"customs_client_code", "exit_point", "free_zone"} <= set(keys)
    assert keys["customs_client_code"].required is True
    assert keys["exit_point"].required is False
    assert "net_mass_kg" in {f.key for f in schema.line_fields}
    _, data, lines = validate_declaration(
        AE,
        _type("EXPORT_DECLARATION"),
        _export(_line("290000000000", net_mass_kg=" 19800.5 "), exit_point="  Jebel  Ali  "),
    )
    assert data["exit_point"] == "Jebel Ali"
    assert lines[0]["net_mass_kg"] == "19800.5"
    assert ("lines.1.data.net_mass_kg", "field_invalid") in _errors(
        "EXPORT_DECLARATION", _export(_line("290000000000", net_mass_kg="-1"))
    )


def test_ac1_a_bare_draft_needs_only_the_client_code() -> None:
    d = DeclarationInput(direction=TradeDirection.EXPORT, data={"customs_client_code": "C-1"})
    assert _validate("EXPORT_DECLARATION", d) == []
    bare = DeclarationInput(direction=TradeDirection.EXPORT)
    assert _errors("EXPORT_DECLARATION", bare) == [("data.customs_client_code", "field_required")]


# --------------------------------------------------------------------------------- AC2


def test_ac2_exit_certificate() -> None:
    schema = schema_for(_type("EXPORT_DECLARATION"))
    cleared, exit_ = schema.event("cleared"), schema.event("exit_certificate")
    assert cleared is not None
    assert exit_ is not None
    assert cleared.effect is CustomsEffect.CLEARED
    assert exit_.effect is CustomsEffect.EXITED
    assert exit_.name == "Exit certificate issued"
    assert (exit_.ref_label, exit_.ref_required) == ("Exit certificate no.", True)
    # Case-insensitive lookup, as the service calls it.
    assert schema.event(" EXIT_CERTIFICATE ") is exit_
    amendment = schema.event("amendment")
    assert amendment is not None
    assert amendment.effect is CustomsEffect.AMENDED
    # Only the exit certificate exits the declaration.
    assert [e.code for e in schema.events if e.effect is CustomsEffect.EXITED] == [
        "exit_certificate"
    ]
    assert schema.event("exit") is None


def test_ac2_imports_clear_but_never_exit() -> None:
    schema = schema_for(_type("IMPORT_DECLARATION"))
    cleared = schema.event("cleared")
    assert cleared is not None
    assert cleared.effect is CustomsEffect.CLEARED
    assert schema.event("amendment") is not None
    assert schema.event("exit_certificate") is None
    assert all(e.effect is not CustomsEffect.EXITED for e in schema.events)


# --------------------------------------------------------------------------------- AC3


def test_ac3_import_trn() -> None:
    dtype = _type("IMPORT_DECLARATION")
    assert dtype.schema is ae_customs.IMPORT_DECLARATION
    # Given: normalised by the AE TRN validator (spaces and dashes dropped).
    issues, data, _ = validate_declaration(AE, dtype, _import(importer_trn="100-1234-5670-0003"))
    assert issues == ()
    assert data["importer_trn"] == TRN
    # Not given (an unregistered importer): fine.
    assert _validate("IMPORT_DECLARATION", _import()) == []
    # Wrong shape: refused with the validator's message.
    for bad in ("12345", "10012345670000A", "1001234567000031"):
        found = [i for i in _validate("IMPORT_DECLARATION", _import(importer_trn=bad))]
        assert [(i.field, i.code) for i in found] == [("data.importer_trn", "field_invalid")]
        assert "TRN" in found[0].message


def test_ac3_import_needs_the_client_code_and_keeps_its_line_customs_value() -> None:
    assert ("data.customs_client_code", "field_required") in _errors(
        "IMPORT_DECLARATION", _import(customs_client_code=None)
    )
    _, _, lines = validate_declaration(
        AE, _type("IMPORT_DECLARATION"), _import(_line("290000000000", customs_value="20500"))
    )
    assert lines[0]["customs_value"] == "20500"
    assert ("lines.1.data.customs_value", "field_invalid") in _errors(
        "IMPORT_DECLARATION", _import(_line("290000000000", customs_value="lots"))
    )
    assert ("data.exit_point", "field_unknown") in _errors(
        "IMPORT_DECLARATION", _import(exit_point="Jebel Ali")
    )
    schema = ae_customs.IMPORT_DECLARATION
    assert schema.value_basis == "CIF"
    assert {"customs_client_code", "importer_trn", "free_zone"} <= {f.key for f in schema.fields}
    assert "customs_value" in {f.key for f in schema.line_fields}


def test_transit_declarations_stay_generic() -> None:
    dtype = _type("TRANSIT_DECLARATION")
    assert dtype.schema is None
    assert schema_for(dtype).event("release") is not None


# --------------------------------------------------------------------------------- AC4


def test_ac4_cif_duty_then_vat() -> None:
    assert AE.customs_value[: len(CUSTOMS_VALUE_RULES)] == CUSTOMS_VALUE_RULES
    rule = AE.customs_value_on(date(2026, 12, 4))
    assert rule is not None
    assert rule.basis is ValueBasis.CIF
    levies = {lv.code: lv for lv in rule.levies}
    duty, vat = levies["CUSTOMS_DUTY"], levies["IMPORT_VAT"]
    order = [lv.code for lv in rule.levies]
    assert order.index("CUSTOMS_DUTY") < order.index("IMPORT_VAT")
    assert duty.base == (CUSTOMS_VALUE,)
    assert duty.rate == Decimal("5")
    assert vat.base == (CUSTOMS_VALUE, "CUSTOMS_DUTY")
    assert vat.rate == Decimal("5")
    # The reverse charge for registrants is stated for the AE tax ticket to use.
    assert any("reverse-charges" in n for n in rule.notes)
    # On AED 10,000 CIF: duty 500, VAT 5% of 10,500 = 525.
    cif = Decimal("10000")
    duty_amount = cif * duty.rate / 100
    assert duty_amount == Decimal("500")
    assert (cif + duty_amount) * vat.rate / 100 == Decimal("525")
    for fact in (rule, duty, vat):
        assert fact.status is FactStatus.TO_VERIFY
        sources = fact.provenance.sources
        assert any(s.startswith("https://") for s in sources)
        assert any("accessed 2026-12-04" in s for s in sources)
        assert fact.provenance.verify


# --------------------------------------------------------------------------------- AC5


def test_ac5_ae_contents_clean() -> None:
    assert problems(AE) == []


def test_ac5_every_schema_datum_is_to_verify_with_dated_sources() -> None:
    assert ae_customs.PROVENANCE
    for name, p in ae_customs.PROVENANCE.items():
        assert p.status is FactStatus.TO_VERIFY, name
        assert p.verify is not None, name
        assert p.verify.startswith("Customs broker (UAE)"), name
        assert any(s.startswith("https://") for s in p.sources), name
        assert any(s.endswith(f"accessed {ae_customs.ACCESSED}") for s in p.sources), name


def test_ac5_schema_copy_reads_well() -> None:
    texts: list[str] = []
    for schema in (ae_customs.EXPORT_DECLARATION, ae_customs.IMPORT_DECLARATION):
        texts += [*schema.notes, schema.number_label, schema.value_basis_label]
        texts += [f.label for f in (*schema.fields, *schema.line_fields)]
        texts += [f.hint for f in (*schema.fields, *schema.line_fields)]
        texts += [e.name for e in schema.events]
    for text in texts:
        assert "agent" not in text.lower(), text
        assert "TODO" not in text, text
        assert text == text.strip()


def test_tariff_schedule_takes_both_lengths_for_both_directions() -> None:
    for direction in TradeDirection:
        assert set(AE.tariff.digits_for(direction)) == {8, 12}
        assert AE.validate_tariff_code("290000000000", direction).ok
        assert AE.validate_tariff_code("29000000", direction).ok
        assert not AE.validate_tariff_code("2900000000", direction).ok
