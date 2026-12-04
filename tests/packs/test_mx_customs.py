"""Mexico customs (#148): pedimento schemas, the MVE and the customs value rule.

Expected values are read from RGCE 2026 Anexo 22 (field 1 of the pedimento, appendices 2, 11, 16),
RGCE rule 1.5.1, Ley Aduanera arts. 43, 64, 65, 89, LFD art. 49 and LIVA arts. 1 and 27, not from
the pack's code. Pedimento numbers and RFCs are synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.base import DeclarationType
from app.packs.customs import (
    DeclarationInput,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    schema_for,
    validate_declaration,
)
from app.packs.facts import CUSTOMS_VALUE, FactStatus, ValueBasis
from app.packs.mx import customs as mx_customs
from app.packs.mx.customs import (
    CLAVES_PEDIMENTO,
    PROVENANCE,
    REGIMENES,
    normalise_pedimento_number,
)
from app.packs.mx.pack import rfc_check_char
from app.packs.registry import get_pack
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

MX = get_pack("MX")
READ_ON = "read 2026-12-04"
OFFICIAL = "https://www.diputados.gob.mx/LeyesBiblio/pdf/"
SAT = "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/"
ARCHIVE = "https://web.archive.org/web/"

# Synthetic: 2026, office 47 (AICM), patent 3001, year digit 6, sequence 000123.
NUMBER = "264730016000123"
PRINTED = "26  47  3001  6000123"  # Anexo 22 field 1: two spaces between groups
COMPANY_RFC = "EXF2001019Z" + rfc_check_char("EXF2001019Z")


def _type(code: str) -> DeclarationType:
    dtype = declaration_type(MX, code)
    assert dtype is not None
    return dtype


def _pedimento(
    direction: TradeDirection = TradeDirection.IMPORT, **overrides: Any
) -> DeclarationInput:
    base = DeclarationInput(
        direction=direction,
        number=NUMBER,
        declaration_date=date(2026, 12, 3),
        customs_office="470",
        value_basis="CIF",
        currency="USD",
        value=Decimal("10000.00"),
        exchange_rate=Decimal("18.50"),
        base_value=Decimal("185000.00"),
        base_currency="MXN",
        data={
            "clave_pedimento": "A1",
            "regimen": "IMD" if direction is TradeDirection.IMPORT else "EXD",
            "aduana_seccion": "470",
            "patente": "3001",
            "rfc": COMPANY_RFC,
            "tipo_cambio": "18.50",
            "fecha_pago": "2026-12-03",
        },
        lines=(
            LineInput(
                1,
                "Acetona 99.5% en tambores de 160 kg",
                "2914110100",
                Decimal("20000"),
                "KGM",
                Decimal("10000.00"),
                {"fraccion_arancelaria": "29141101", "nico": "00"},
            ),
        ),
    )
    return replace(base, **overrides)


def _issues(d: DeclarationInput, code: str = "PEDIMENTO_IMPORT") -> list[tuple[str, str, str]]:
    issues, _, _ = validate_declaration(MX, _type(code), d)
    return [(i.field, i.code, i.severity.value) for i in issues]


def _errors(d: DeclarationInput, code: str = "PEDIMENTO_IMPORT") -> list[str]:
    return [c for _, c, s in _issues(d, code) if s == IssueSeverity.ERROR.value]


def _with_data(d: DeclarationInput, **data: Any) -> DeclarationInput:
    return replace(d, data={**d.data, **data})


# --- wiring


def test_declaration_types_keep_their_codes_and_carry_schemas() -> None:
    assert [(d.code, d.direction, d.schema is not None) for d in MX.declarations] == [
        ("PEDIMENTO_EXPORT", TradeDirection.EXPORT, True),
        ("PEDIMENTO_IMPORT", TradeDirection.IMPORT, True),
        ("MVE", TradeDirection.IMPORT, True),
    ]
    assert schema_for(_type("PEDIMENTO_IMPORT")).number_label == "Número de pedimento"
    assert schema_for(_type("pedimento_export")).number_label == "Número de pedimento"


@pytest.mark.parametrize("code", ["PEDIMENTO_EXPORT", "PEDIMENTO_IMPORT"])
def test_a_valid_pedimento_has_no_issues(code: str) -> None:
    direction = TradeDirection.EXPORT if code == "PEDIMENTO_EXPORT" else TradeDirection.IMPORT
    d = _pedimento(direction)
    if direction is TradeDirection.EXPORT:
        d = replace(d, value_basis=None)
    assert _issues(d, code) == []


# --- AC1: the pedimento number


@pytest.mark.parametrize(
    "number",
    [
        NUMBER,
        PRINTED,
        "26 47 3001 6000123",  # the ticket's example, one space per group
        "2647 3001 6000123",
    ],
)
def test_ac1_pedimento_number_shape(number: str) -> None:
    assert _errors(_pedimento(number=number)) == []
    assert normalise_pedimento_number(number) == NUMBER


@pytest.mark.parametrize("number", [PRINTED, "26 47 3001 6000123", "2647 3001 6000123"])
def test_ac1_a_spaced_number_warns_it_is_stored_as_typed(number: str) -> None:
    # The core stores and compares the number as typed, so the spaced form is accepted (AC1) but
    # flagged: it wouldn't be caught as a duplicate of the 15 digits.
    issues, _, _ = validate_declaration(MX, _type("PEDIMENTO_IMPORT"), _pedimento(number=number))
    assert [(i.field, i.code, i.severity) for i in issues] == [
        ("number", "pedimento_spaced", IssueSeverity.WARNING)
    ]
    assert NUMBER in issues[0].message


@pytest.mark.parametrize(
    "number",
    [
        "26-47-3001-600012",  # the ticket's example: 14 digits (and dashes)
        "26473001600012",  # 14 digits
        "2647300160001234",  # 16 digits
        "26 47 3001 600012A",  # a letter
        "AB 47 3001 6000123",
        "264 73001 6000123",  # spaces in the wrong places
        "26 47 3001 6 000123",  # no space between the year digit and the sequence
        "26   47 3001 6000123",  # three spaces
    ],
)
def test_ac1_pedimento_number_bad_shapes_are_refused(number: str) -> None:
    assert ("number", "number_format", "error") in _issues(_pedimento(number=number))
    assert normalise_pedimento_number(number) is None


def test_ac1_number_hint_shows_the_layout() -> None:
    issues, _, _ = validate_declaration(
        MX, _type("PEDIMENTO_IMPORT"), _pedimento(number="26473001600012")
    )
    assert "15 digits" in issues[0].message
    assert "Número de pedimento" in issues[0].message


def test_ac1_the_sequence_starts_at_000001() -> None:
    assert "pedimento_sequence" in _errors(_pedimento(number="264730016000000"))
    assert _errors(_pedimento(number="264730016000001")) == []


def test_ac1_number_parts_disagreeing_with_the_pedimento_warn() -> None:
    warnings = {c for _, c, s in _issues(_pedimento(number="254830025000123")) if s == "warning"}
    assert warnings == {
        "pedimento_year",
        "pedimento_year_digit",
        "pedimento_office",
        "pedimento_patente",
    }
    assert _errors(_pedimento(number="254830025000123")) == []


def test_customs_office_is_three_digits_and_required_to_file() -> None:
    assert "office_format" in _errors(_pedimento(customs_office="47"))
    assert "office_required" in _errors(_pedimento(customs_office=None))
    draft = _pedimento(number=None, declaration_date=None, customs_office=None)
    assert "office_required" not in _errors(draft)


# --- AC2: claves de pedimento


def test_ac2_clave_choices() -> None:
    codes = [c for c, _ in CLAVES_PEDIMENTO]
    assert len(codes) == len(set(codes)) == 76
    # Anexo 22 appendix 2: a sample from each part.
    for code in ("A1", "A3", "L1", "T1", "V1", "IN", "AF", "RT", "BB", "A4", "F8", "M3", "T3"):
        assert code in codes
    assert {"R1", "CT", "GC"} <= set(codes)
    for code in codes:
        assert _errors(_with_data(_pedimento(), clave_pedimento=code)) == []


@pytest.mark.parametrize("clave", ["ZZ", "A2", "a1", "A1 ", "IMD"])
def test_ac2_unknown_claves_are_refused(clave: str) -> None:
    issues = _issues(_with_data(_pedimento(), clave_pedimento=clave))
    if clave == "A1 ":  # stripped, then accepted
        assert issues == []
        return
    assert ("data.clave_pedimento", "field_invalid", "error") in issues


def test_regimen_choices_are_appendix_16() -> None:
    assert [c for c, _ in REGIMENES] == [
        "IMD", "EXD", "ITR", "ITE", "ETR", "ETE", "DFI", "RFE", "TRA", "RFS",
    ]  # fmt: skip
    assert "field_invalid" in _errors(_with_data(_pedimento(), regimen="DEF"))


# --- AC3: the RFC


def test_ac3_rfc_validated() -> None:
    _, data, _ = validate_declaration(
        MX, _type("PEDIMENTO_IMPORT"), _with_data(_pedimento(), rfc=COMPANY_RFC.lower())
    )
    assert data["rfc"] == COMPANY_RFC
    for bad in ("EXF200101", "EXF2013019ZA", "123456789012"):
        assert ("data.rfc", "field_invalid", "error") in _issues(_with_data(_pedimento(), rfc=bad))


@pytest.mark.parametrize("generic", ["XAXX010101000", "XEXX010101000", "xexx010101000"])
def test_ac3_generic_rfcs_pass_as_the_validator_defines(generic: str) -> None:
    from app.packs.mx.pack import validate_rfc

    assert validate_rfc(generic).ok
    issues, data, _ = validate_declaration(
        MX, _type("PEDIMENTO_IMPORT"), _with_data(_pedimento(), rfc=generic)
    )
    assert issues == ()
    assert data["rfc"] == generic.upper()


def test_ac3_rfc_check_character_mismatch_warns() -> None:
    wrong = COMPANY_RFC[:-1] + ("0" if COMPANY_RFC[-1] != "0" else "1")
    issues = _issues(_with_data(_pedimento(), rfc=wrong))
    assert issues == [("data.rfc", "rfc_check_character", "warning")]


def test_ac3_the_mve_validates_the_rfc_too() -> None:
    mve = DeclarationInput(direction=TradeDirection.IMPORT, data={"rfc": "BAD"})
    assert ("data.rfc", "field_invalid", "error") in _issues(mve, "MVE")


# --- lines


def test_lines_take_fraccion_and_nico() -> None:
    line = _pedimento().lines[0]
    bad = replace(line, data={"fraccion_arancelaria": "2914110", "nico": "0"})
    issues = _issues(_pedimento(lines=(bad,)))
    assert ("lines.1.data.fraccion_arancelaria", "field_invalid", "error") in issues
    assert ("lines.1.data.nico", "field_invalid", "error") in issues
    orphan = replace(line, data={"nico": "00"})
    assert "fraccion_required" in _errors(_pedimento(lines=(orphan,)))
    other = replace(line, data={"fraccion_arancelaria": "29141102", "nico": "00"})
    assert _issues(_pedimento(lines=(other,))) == [
        ("lines.1.data.fraccion_arancelaria", "fraccion_differs", "warning")
    ]


def test_valuation_method_zero_is_for_exports_only() -> None:
    line = _pedimento().lines[0]
    imp = replace(line, data={**line.data, "metodo_valoracion": "0"})
    assert "field_invalid" in _errors(_pedimento(lines=(imp,)))
    ok = replace(line, data={**line.data, "metodo_valoracion": "1", "vinculacion": "0"})
    assert _errors(_pedimento(lines=(ok,))) == []
    exp = replace(line, data={**line.data, "metodo_valoracion": "0"})
    export = replace(_pedimento(TradeDirection.EXPORT, lines=(exp,)), value_basis=None)
    assert _errors(export, "PEDIMENTO_EXPORT") == []


# --- events and facts


def test_events_map_to_generic_effects() -> None:
    imp = schema_for(_type("PEDIMENTO_IMPORT"))
    exp = schema_for(_type("PEDIMENTO_EXPORT"))
    assert [(e.code, e.effect) for e in exp.events] == [
        ("modulado", CustomsEffect.CLEARED),
        ("exited", CustomsEffect.EXITED),
        ("rectificacion", CustomsEffect.AMENDED),
    ]
    assert [e.code for e in imp.events] == ["modulado", "rectificacion"]
    rectificacion = imp.event("RECTIFICACION")
    assert rectificacion is not None
    assert rectificacion.ref_required
    assert imp.value_basis == "CIF"
    assert exp.value_basis is None


def test_facts_report_clave_payment_and_clearance() -> None:
    facts = facts_of(_type("PEDIMENTO_IMPORT"), _pedimento(), frozenset({CustomsEffect.CLEARED}))
    assert facts == {
        "clave_pedimento": "A1",
        "regimen": "IMD",
        "paid": True,
        "cleared": True,
        "exited": False,
    }


def test_mve_records_its_references() -> None:
    mve = DeclarationInput(
        direction=TradeDirection.IMPORT,
        data={
            "rfc": COMPANY_RFC,
            "pedimento": "26 47 3001 6000123",
            "acuse_valor": "COVE26SYNTH01",
            "metodo_valoracion": "1",
            "vinculacion": "0",
        },
    )
    issues, data, _ = validate_declaration(MX, _type("MVE"), mve)
    assert issues == ()
    assert data["pedimento"] == NUMBER
    bad = replace(mve, data={**mve.data, "pedimento": "26-47-3001-600012"})
    assert ("data.pedimento", "field_invalid", "error") in _issues(bad, "MVE")
    events = schema_for(_type("MVE")).events
    assert [(e.code, e.effect) for e in events] == [("nueva_manifestacion", CustomsEffect.AMENDED)]


def test_import_pedimento_declares_the_mve_e_document() -> None:
    d = _with_data(_pedimento(), e_document_mve="0123456789ABC")
    assert _issues(d) == []
    assert "field_unknown" in _errors(
        _with_data(_pedimento(TradeDirection.EXPORT), e_document_mve="X"), "PEDIMENTO_EXPORT"
    )


def test_schema_provenance_is_to_verify_with_url_and_date() -> None:
    assert set(PROVENANCE) == {
        "pedimento_number",
        "claves_pedimento",
        "regimenes",
        "aduana_seccion",
        "line_fields",
        "events",
        "mve",
    }
    for p in PROVENANCE.values():
        assert p.status is FactStatus.TO_VERIFY
        assert READ_ON in p.sources
        assert any(s.startswith(SAT) for s in p.sources)
        assert any(s.startswith(ARCHIVE) for s in p.sources)
        assert p.verify
        assert "Mexico" in p.verify
    assert mx_customs.ANEXO_22.startswith(SAT)


# --- AC4: customs value and levies


def test_ac4_levies_sourced() -> None:
    rule = MX.customs_value_on(date(2026, 12, 4))
    assert rule is not None
    assert rule.basis is ValueBasis.CIF
    assert "64" in rule.legal_basis
    assert "65" in rule.legal_basis
    # Order and bases: IGI on the value (tariff rate), DTA 8 per thousand of the value,
    # IVA 16% on value + IGI + DTA.
    assert [(lv.code, lv.base, lv.rate) for lv in rule.levies] == [
        ("IGI", (CUSTOMS_VALUE,), None),
        ("DTA", (CUSTOMS_VALUE,), Decimal("0.8")),
        ("IVA", (CUSTOMS_VALUE, "IGI", "DTA"), Decimal("16")),
    ]
    expected_sources = {
        "IGI": f"{OFFICIAL}LAdua.pdf",
        "DTA": f"{OFFICIAL}LFD.pdf",
        "IVA": f"{OFFICIAL}LIVA.pdf",
    }
    for fact in (rule, *rule.levies):
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY
        assert READ_ON in p.sources
        assert any(s.startswith(OFFICIAL) for s in p.sources)
        assert any(s.startswith(ARCHIVE) for s in p.sources)
        assert p.verify
        assert "Mexico" in p.verify
    for levy in rule.levies:
        assert expected_sources[levy.code] in levy.provenance.sources


def test_ac4_worked_cascade_on_a_definitive_import() -> None:
    # Synthetic: customs value MXN 185,000.00 and a tariff rate of 10% for the IGI. LFD art. 49
    # fr. I: DTA 8 per thousand = 1,480.00. LIVA art. 27: IVA 16% of 185,000 + 18,500 + 1,480.
    rule = MX.customs_value_on(date(2026, 12, 4))
    assert rule is not None
    amounts: dict[str, Decimal] = {CUSTOMS_VALUE: Decimal("185000.00")}
    tariff_rate = Decimal("10")
    for levy in rule.levies:
        rate = levy.rate if levy.rate is not None else tariff_rate
        base = sum((amounts[part] for part in levy.base), Decimal(0))
        amounts[levy.code] = (base * rate / 100).quantize(Decimal("0.01"))
    assert amounts["IGI"] == Decimal("18500.00")
    assert amounts["DTA"] == Decimal("1480.00")
    assert amounts["IVA"] == Decimal("32796.80")


def test_ac4_levies_have_register_entries() -> None:
    register = vr.load_register()
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    for key in (
        "pack:MX:customs_value",
        "pack:MX:customs_value:levy:IGI",
        "pack:MX:customs_value:levy:DTA",
        "pack:MX:customs_value:levy:IVA",
    ):
        assert key in anchored


# --- AC5: the pack stays clean


def test_ac5_mx_contents_clean() -> None:
    assert problems(MX) == []
    _, result, _ = vr.build()
    assert not [o for o in result.unregistered if o.path.startswith("app/packs/mx/")]
    assert not [d for d in result.unregistered_data if d.key.startswith("pack:MX:")]
    assert not [s for s in result.stale if s[0].startswith("MX-")]
