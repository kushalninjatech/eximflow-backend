"""UAE export and import declaration schemas (#114): customs client code, 12-digit Integrated
Customs Tariff lines for GCC trade and imports, 8 digits for free zones and exports to the rest of
the world (Dubai Customs Notice 10/2025 clarification), the exit certificate, the importer's TRN, and the CIF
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
    # A valid GCC export with a 12-digit line has no issue at all.
    assert _validate("EXPORT_DECLARATION", _export(gcc_trade=True)) == []
    # The customs client code is required.
    assert ("data.customs_client_code", "field_required") in _errors(
        "EXPORT_DECLARATION", _export(customs_client_code=None)
    )
    assert ("data.customs_client_code", "field_required") in _errors(
        "EXPORT_DECLARATION", _export(customs_client_code="  ")
    )
    # The ticket's examples: 12 digits valid (never an error), 10 digits refused.
    assert _errors("EXPORT_DECLARATION", _export(_line("290000000000"))) == []
    assert _errors("EXPORT_DECLARATION", _export(_line("290000000000"), gcc_trade=True)) == []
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


# Flows that keep 8 digits (Notice 10/2025 clarification): free-zone declarations other than GCC
# trade, and local exports to the rest of the world (an export not marked GCC trade).
EIGHT_DIGIT_FLOWS = [
    ("EXPORT_DECLARATION", {}),
    ("EXPORT_DECLARATION", {"free_zone": False, "gcc_trade": False}),
    ("EXPORT_DECLARATION", {"free_zone": True}),
    ("IMPORT_DECLARATION", {"free_zone": True}),
    ("IMPORT_DECLARATION", {"free_zone": True, "gcc_trade": False}),
]
# Flows the 12-digit tariff applies to: GCC trade (in or out of a free zone too) and imports into
# the local market.
TWELVE_DIGIT_FLOWS = [
    ("EXPORT_DECLARATION", {"gcc_trade": True}),
    ("EXPORT_DECLARATION", {"gcc_trade": True, "free_zone": True}),
    ("IMPORT_DECLARATION", {}),
    ("IMPORT_DECLARATION", {"free_zone": False}),
    ("IMPORT_DECLARATION", {"gcc_trade": True, "free_zone": True}),
]


def _build(code: str, *lines: LineInput, **data: Any) -> DeclarationInput:
    return (_export if code == "EXPORT_DECLARATION" else _import)(*lines, **data)


@pytest.mark.parametrize(("code", "flags"), EIGHT_DIGIT_FLOWS)
def test_ac1_eight_digits_are_accepted_in_a_free_zone(code: str, flags: dict[str, bool]) -> None:
    assert _validate(code, _build(code, _line("29000000"), **flags)) == []
    assert _validate(code, _build(code, _line("2900.00.00"), **flags)) == []


@pytest.mark.parametrize(("code", "flags"), EIGHT_DIGIT_FLOWS)
def test_ac1_twelve_digits_warn_where_customs_forbids_them(
    code: str, flags: dict[str, bool]
) -> None:
    """Notice 10/2025 clarification: 12-digit codes "cannot be used" for free-zone in/out other
    than GCC or local exports to the rest of the world, and using them "may attract appropriate
    penalties": accepted (never refused), with a warning."""
    d = _build(code, _line("290000000000"), **flags)
    assert _errors(code, d) == []
    assert _warnings(code, d) == [("lines.1.tariff_code", "tariff_code_12_digits")]
    warning = next(iter(_validate(code, d)))
    assert "8-digit" in warning.message
    assert "free-zone" in warning.message
    assert "rest of the world" in warning.message
    assert "GCC trade" in warning.message


@pytest.mark.parametrize(("code", "flags"), TWELVE_DIGIT_FLOWS)
def test_ac1_twelve_digits_never_warn_on_gcc_trade_or_imports(
    code: str, flags: dict[str, bool]
) -> None:
    assert _validate(code, _build(code, _line("290000000000"), **flags)) == []
    assert _validate(code, _build(code, _line("2900.00.00.0000"), **flags)) == []


@pytest.mark.parametrize(("code", "flags"), TWELVE_DIGIT_FLOWS)
def test_ac1_eight_digits_on_gcc_trade_or_imports_warn_but_never_block(
    code: str, flags: dict[str, bool]
) -> None:
    """Customs Notice 02/2026: 8-digit codes stay accepted on every declaration until further
    notice, so where 12 digits apply they warn."""
    d = _build(code, _line("29000000"), **flags)
    assert _errors(code, d) == []
    assert _warnings(code, d) == [("lines.1.tariff_code", "tariff_code_8_digits")]
    warning = next(iter(_validate(code, d)))
    assert "12-digit" in warning.message


def test_ac1_free_zone_and_gcc_trade_must_be_yes_or_no() -> None:
    assert ("data.free_zone", "field_invalid") in _errors(
        "EXPORT_DECLARATION", _export(free_zone="yes")
    )
    assert ("data.gcc_trade", "field_invalid") in _errors(
        "IMPORT_DECLARATION", _import(gcc_trade="yes")
    )


def test_ac1_each_line_of_the_wrong_length_is_flagged_once() -> None:
    lines = (
        LineInput(1, "Acetone", "290000000000"),
        LineInput(2, "Toluene", "29020000"),
        LineInput(3, "Xylene", "2902.41.00"),
        LineInput(4, "No code yet"),
    )
    assert _warnings("EXPORT_DECLARATION", _export(*lines, gcc_trade=True)) == [
        ("lines.2.tariff_code", "tariff_code_8_digits"),
        ("lines.3.tariff_code", "tariff_code_8_digits"),
    ]
    assert _warnings("EXPORT_DECLARATION", _export(*lines)) == [
        ("lines.1.tariff_code", "tariff_code_12_digits"),
    ]


def test_ac1_export_fields_and_lines() -> None:
    schema = ae_customs.EXPORT_DECLARATION
    keys = {f.key: f for f in schema.fields}
    assert {"customs_client_code", "exit_point", "free_zone", "gcc_trade"} <= set(keys)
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
    assert {"customs_client_code", "importer_trn", "free_zone", "gcc_trade"} <= {
        f.key for f in schema.fields
    }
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
