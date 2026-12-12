"""EU export declaration schema (AES, ADR 0330): the MRN with its procedure identifier, the B1 key
data, the release and exit events. All numbers are synthetic."""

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
from app.packs.eu.customs import (
    EXPORT_SCHEMA,
    MRN,
    PROCEDURE_IDENTIFIERS,
    PROVENANCE,
    READ_ON,
    procedure_letter,
)
from app.packs.facts import FactStatus
from app.packs.registry import get_pack
from tests.packs.pack_contents import problems

EU = get_pack("EU")
DE = get_pack("DE")
MRN_A = "26DE123456789012A3"  # synthetic, the ticket's example shape


def _type(code: str = "EU") -> DeclarationType:
    dtype = declaration_type(get_pack(code), "EXPORT_DECLARATION")
    assert dtype is not None
    return dtype


def _export(**overrides: Any) -> DeclarationInput:
    base = DeclarationInput(
        direction=TradeDirection.EXPORT,
        number=MRN_A,
        declaration_date=date(2026, 12, 3),
        customs_office="DE004851",
        value_basis="FOB",
        currency="USD",
        value=Decimal("20000.00"),
        exchange_rate=Decimal("0.92"),
        base_value=Decimal("18400.00"),
        base_currency="EUR",
        data={
            "declaration_type": "EX",
            "procedure_code": "1000",
            "additional_procedure_codes": "B02",
            "office_of_export": "DE004851",
            "office_of_exit": "NL000396",
            "location_of_goods": "B Y DEAWB0000000001",
            "delivery_terms": "FOB",
            "exporter_eori": "DE1234567890123",
        },
        lines=(
            LineInput(
                1,
                "Acetone 99.5% min, 160 kg drums",
                "29141100",
                Decimal("20000"),
                "KGM",
                Decimal("20000.00"),
                {
                    "commodity_code": "29141100",
                    "procedure_code": "1000",
                    "net_mass_kg": "20000",
                    "statistical_value": "18400.00",
                    "supporting_documents": "N380 N935",
                },
            ),
        ),
    )
    return replace(base, **overrides)


def _issues(d: DeclarationInput, code: str = "EU") -> list[tuple[str, str, IssueSeverity]]:
    issues, _, _ = validate_declaration(get_pack(code), _type(code), d)
    return [(i.field, i.code, i.severity) for i in issues]


def _errors(d: DeclarationInput, code: str = "EU") -> list[str]:
    return [c for _, c, s in _issues(d, code) if s is IssueSeverity.ERROR]


def _warnings(d: DeclarationInput) -> list[str]:
    return [c for _, c, s in _issues(d) if s is IssueSeverity.WARNING]


def _data(**changes: Any) -> dict[str, Any]:
    data = dict(_export().data)
    data.update(changes)
    return {k: v for k, v in data.items() if v is not None}


# --------------------------------------------------------------------------------- AC1


def test_ac1_valid_export_declaration() -> None:
    for code in ("EU", "DE", "FR"):
        dtype = _type(code)
        assert schema_for(dtype) is EXPORT_SCHEMA
        issues, data, lines = validate_declaration(get_pack(code), dtype, _export())
        assert issues == (), code
        assert data["exporter_eori"] == "DE1234567890123"
        assert data["procedure_code"] == "1000"
        assert (data["office_of_export"], data["office_of_exit"]) == ("DE004851", "NL000396")
        assert lines[0]["commodity_code"] == "29141100"
        assert lines[0]["net_mass_kg"] == "20000"
        assert lines[0]["supporting_documents"] == "N380 N935"


def test_ac1_the_ticket_example_validates_with_type_and_procedure_only() -> None:
    d = _export(data={"declaration_type": "EX", "procedure_code": "1000"}, lines=())
    assert _issues(d) == []


def test_ac1_the_de_acceptance_shape_validates_without_pack_data() -> None:
    """The DE acceptance case files an MRN ending E8 with no pack data and the office DE004851."""
    d = _export(
        number="26DE000000000042E8",
        data={},
        lines=(LineInput(1, "Acetone", "29141100", Decimal("20000"), "KGM", Decimal("20000")),),
    )
    assert _issues(d, "DE") == []


def test_ac1_values_are_normalised() -> None:
    d = _export(
        data=_data(
            exporter_eori=" de1234567890123 ",
            office_of_exit="nl000396",
            procedure_code="10 00",
            additional_procedure_codes="b02, 1cg b02",
        )
    )
    issues, data, _ = validate_declaration(EU, _type(), d)
    assert issues == ()
    assert data["exporter_eori"] == "DE1234567890123"
    assert data["office_of_exit"] == "NL000396"
    assert data["procedure_code"] == "1000"
    assert data["additional_procedure_codes"] == "B02 1CG"


def test_ac1_schema_shape_follows_the_contract() -> None:
    s = EXPORT_SCHEMA
    assert (s.number_label, s.number_pattern) == ("MRN", MRN)
    assert s.number_hint
    assert {f.key for f in s.fields} == {
        "declaration_type", "procedure_code", "additional_procedure_codes", "office_of_export",
        "office_of_exit", "location_of_goods", "delivery_terms", "exporter_eori",
    }  # fmt: skip
    assert {f.key for f in s.line_fields} == {
        "commodity_code", "procedure_code", "net_mass_kg", "statistical_value",
        "supporting_documents",
    }  # fmt: skip
    assert not any(f.required for f in (*s.fields, *s.line_fields))
    declaration = next(f for f in s.fields if f.key == "declaration_type")
    assert declaration.choice_values() == ("EX", "CO")
    terms = next(f for f in s.fields if f.key == "delivery_terms")
    assert {"EXW", "FCA", "FOB", "CIF", "DAP", "DDP", "XXX"} <= set(terms.choice_values())


# --------------------------------------------------------------------------------- AC2


@pytest.mark.parametrize(
    "number",
    [
        "26DE12345678901A3",  # 17 characters
        "26DE1234567890123A3",  # 19 characters
        "26de123456789012A3",  # lowercase country
        "2XDE123456789012A3",  # year not digits
        "26DE123456789012a3",  # lowercase procedure letter
        "26DE1234567890121" + "3",  # a digit where the procedure letter goes
        "26DE123456789012A-",  # check character not a letter or digit
    ],
)
def test_ac2_mrn_shape_is_refused(number: str) -> None:
    assert _errors(_export(number=number)) == ["number_format"]


@pytest.mark.parametrize("letter", ["C", "D", "J", "M", "P", "R", "T", "U", "V", "W", "Z", "F"])
def test_ac2_mrn_shape_and_procedure_letter(letter: str) -> None:
    number = f"26DE123456789012{letter}3"
    assert len(number) == 18
    issues = _issues(_export(number=number))
    assert issues == [("number", "mrn_procedure_letter", IssueSeverity.ERROR)]


def test_ac2_the_letter_table_is_annex_b_d_e_12_01_001() -> None:
    """Every letter of the Annex B table (OJ L 63, 23.2.2021), with Annex B's meaning for M."""
    assert set(PROCEDURE_IDENTIFIERS) == set("ABCDEJKLMPRSTUVWZ")
    assert PROCEDURE_IDENTIFIERS["M"] == (
        "transit declaration and exit summary declaration and entry summary declaration"
    )
    assert PROCEDURE_IDENTIFIERS["P"].startswith("proof of the customs status")


@pytest.mark.parametrize(
    ("letter", "said"),
    [
        ("M", "marks transit declaration and exit summary declaration and entry summary"),
        ("P", "marks proof of the customs status of Union goods"),
        ("U", "marks temporary storage declaration."),
        ("W", "marks temporary storage declaration and entry summary declaration."),
        ("Z", "marks arrival notification."),
        ("F", "isn't a procedure letter."),
    ],
)
def test_ac2_letter_message_follows_annex_b(letter: str, said: str) -> None:
    number = f"26DE123456789012{letter}3"
    issues, _, _ = validate_declaration(EU, _type(), _export(number=number))
    assert said in issues[0].message


@pytest.mark.parametrize(
    ("letter", "kind", "ok"),
    [
        ("A", "EX", True),
        ("B", "EX", True),
        ("E", "EX", False),
        ("A", "CO", True),
        ("B", "CO", True),
        ("E", "CO", True),
    ],
)
def test_ac2_procedure_letter_matches_declaration_type(letter: str, kind: str, ok: bool) -> None:
    d = _export(number=f"26DE123456789012{letter}3", data=_data(declaration_type=kind))
    expected = [] if ok else ["mrn_procedure_letter_mismatch"]
    assert _errors(d) == expected


def test_ac2_letter_message_names_the_procedure() -> None:
    issues, _, _ = validate_declaration(EU, _type(), _export(number="26DE123456789012C3"))
    assert "exit summary declaration only" in issues[0].message
    assert "agent" not in issues[0].message.lower()


def test_ac2_the_check_character_is_shape_only_and_to_verify() -> None:
    """Annex B gives no algorithm for the check digit: any letter or digit is accepted."""
    for check in "0123456789AZ":
        assert _errors(_export(number=f"26DE123456789012A{check}")) == []
    assert PROVENANCE["check_character"].status is FactStatus.TO_VERIFY


def test_ac2_procedure_letter_helper() -> None:
    assert procedure_letter(MRN_A) == "A"
    assert procedure_letter("26DE0000000000E8") is None
    assert procedure_letter(None) is None
    assert set("ABCDE") <= set(PROCEDURE_IDENTIFIERS)


# ------------------------------------------------------------------- field and rule checks


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"declaration_type": "EU"}, "field_invalid"),
        ({"declaration_type": "IM"}, "field_invalid"),
        ({"procedure_code": "100"}, "field_invalid"),
        ({"procedure_code": "10A0"}, "field_invalid"),
        ({"additional_procedure_codes": "B2"}, "field_invalid"),
        ({"office_of_export": "D004851"}, "field_invalid"),
        ({"office_of_exit": "NL00039"}, "field_invalid"),
        ({"office_of_exit": "1L000396"}, "field_invalid"),
        ({"delivery_terms": "FOX"}, "field_invalid"),
        ({"exporter_eori": "US1234567890123"}, "field_invalid"),
        ({"exporter_eori": "DE"}, "field_invalid"),
        ({"unknown": "x"}, "field_unknown"),
    ],
)
def test_invalid_header_fields_are_refused(changes: dict[str, Any], code: str) -> None:
    assert _errors(_export(data=_data(**changes))) == [code]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"commodity_code": "291411"}, "field_invalid"),
        ({"procedure_code": "10000"}, "field_invalid"),
        ({"net_mass_kg": "-1"}, "field_invalid"),
        ({"statistical_value": "abc"}, "field_invalid"),
        ({"supporting_documents": "N38"}, "field_invalid"),
    ],
)
def test_invalid_line_fields_are_refused(changes: dict[str, Any], code: str) -> None:
    line = _export().lines[0]
    d = _export(lines=(replace(line, data={**line.data, **changes}),))
    assert _errors(d) == [code]


def test_office_pattern_on_the_generic_office() -> None:
    assert _errors(_export(customs_office="DE-04851")) == ["office_format"]


def test_unusual_procedure_is_a_warning() -> None:
    line = _export().lines[0]
    d = _export(
        data=_data(procedure_code="4000"),
        lines=(replace(line, data={**line.data, "procedure_code": "7100"}),),
    )
    issues = _issues(d)
    assert issues == [
        ("data.procedure_code", "procedure_code_unusual", IssueSeverity.WARNING),
        ("lines.1.data.procedure_code", "procedure_code_unusual", IssueSeverity.WARNING),
    ]


@pytest.mark.parametrize("requested", ["10", "11", "21", "22", "23", "31", "76", "77"])
def test_export_procedures_are_known(requested: str) -> None:
    assert _warnings(_export(data=_data(procedure_code=f"{requested}00"))) == []


def test_office_of_export_differing_from_the_declarations_office_is_a_warning() -> None:
    assert _warnings(_export(data=_data(office_of_export="FR000730"))) == [
        "office_of_export_differs"
    ]


def test_commodity_code_differing_from_the_tariff_code_is_a_warning() -> None:
    line = _export().lines[0]
    d = _export(lines=(replace(line, data={**line.data, "commodity_code": "29141900"}),))
    assert _warnings(d) == ["commodity_code_differs"]


# --------------------------------------------------------------------------------- AC3


def test_ac3_release_then_exit() -> None:
    schema = schema_for(_type("DE"))
    release, exit_ = schema.event("release"), schema.event("EXIT")
    assert release is not None
    assert exit_ is not None
    assert release.effect is CustomsEffect.CLEARED
    assert exit_.effect is CustomsEffect.EXITED
    assert (exit_.ref_label, exit_.ref_required) == ("Exit results / MRN", True)
    assert [e.code for e in schema.events] == ["release", "exit", "amendment"]

    d, dtype = _export(), _type("DE")
    filed = facts_of(dtype, d, frozenset())
    cleared = facts_of(dtype, d, frozenset({release.effect}))
    exited = facts_of(dtype, d, frozenset({release.effect, exit_.effect}))
    assert (filed["released"], filed["exit_confirmed"]) == (False, False)
    assert (cleared["released"], cleared["exit_confirmed"]) == (True, False)
    assert (exited["released"], exited["exit_confirmed"]) == (True, True)
    assert exited["procedure_identifier"] == "A"
    assert exited["declaration_type"] == "EX"


def test_ac3_amendment_and_unknown_events() -> None:
    amendment = EXPORT_SCHEMA.event("amendment")
    assert amendment is not None
    assert amendment.effect is CustomsEffect.AMENDED
    assert EXPORT_SCHEMA.event("leo") is None


def test_facts_without_pack_data() -> None:
    facts = facts_of(_type(), _export(number=None, declaration_date=None, data={}), frozenset())
    assert facts == {
        "declaration_type": None,
        "procedure_identifier": None,
        "released": False,
        "exit_confirmed": False,
    }


def test_other_eu_declaration_types_stay_generic() -> None:
    # IMPORT_DECLARATION gets the H1 schema in #197.
    for code in ("EXIT_SUMMARY", "ENTRY_SUMMARY", "TRANSIT"):
        dtype = declaration_type(EU, code)
        assert dtype is not None
        assert dtype.schema is None


# --------------------------------------------------------------------------------- AC5


def test_ac5_eu_and_de_contents_clean() -> None:
    assert problems(EU) == []
    assert problems(DE) == []
    assert problems(get_pack("FR")) == []


def test_ac5_every_schema_datum_is_to_verify_with_dated_sources() -> None:
    assert PROVENANCE
    for name, p in PROVENANCE.items():
        assert p.status is FactStatus.TO_VERIFY, name
        assert p.verify is not None, name
        assert p.verify.startswith("Customs broker (EU)"), name
        assert all(s.startswith("https://") for s in p.sources), name
        assert any(READ_ON in s for s in p.sources), name


def test_ac5_schema_copy_reads_well() -> None:
    texts = [*EXPORT_SCHEMA.notes, EXPORT_SCHEMA.number_hint, EXPORT_SCHEMA.office_hint]
    texts += [f.label for f in (*EXPORT_SCHEMA.fields, *EXPORT_SCHEMA.line_fields)]
    texts += [f.hint for f in (*EXPORT_SCHEMA.fields, *EXPORT_SCHEMA.line_fields)]
    texts += [e.name for e in EXPORT_SCHEMA.events]
    for text in texts:
        assert "agent" not in text.lower(), text
        assert "TODO" not in text, text
        assert text == text.strip()
