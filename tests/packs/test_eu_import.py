"""EU import (#197, ADR 0330 "Import"): the H1 declaration schema, import VAT per member state,
the EUR 3 low-value duty and the authorised CBAM declarant. All numbers are synthetic."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.base import CountryPack, DeclarationType, PackParameter
from app.packs.customs import (
    DeclarationInput,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    validate_declaration,
)
from app.packs.eu import pack as eu_pack
from app.packs.eu.customs import IMPORT_PROVENANCE, IMPORT_SCHEMA, READ_ON
from app.packs.eu.facts import (
    CBAM_DECLARANT,
    CUSTOMS_VALUE_RULES,
    IMPORT_CUSTOMS_VALUE_RULES,
    IMPORT_VAT_LEVIES,
    LOW_VALUE_DUTY,
)
from app.packs.facts import CUSTOMS_VALUE, CustomsValueRule, FactStatus, ImportLevy, PackFact
from app.packs.registry import EU_MEMBER_STATES, get_pack
from tests.packs.pack_contents import problems

EU = get_pack("EU")
MRN_R = "26FR123456789012R3"  # synthetic: procedure letter R, import declaration only
MRN_S = "26DE123456789012S7"  # synthetic: procedure letter S, import + entry summary
IMPORTER = "FR12345678901"  # synthetic EORI
TSHIRT, WATCH = "6109100010", "9102110000"  # synthetic 10-digit TARIC codes


def _type(code: str = "EU") -> DeclarationType:
    dtype = declaration_type(get_pack(code), "IMPORT_DECLARATION")
    assert dtype is not None
    return dtype


def _line(n: int, taric: str, **data: Any) -> LineInput:
    return LineInput(
        n,
        "Cotton T-shirts",
        taric,
        Decimal("500"),
        "PCE",
        Decimal("2500.00"),
        {"commodity_code": taric, "customs_value": "2500.00", **data},
    )


def _import(**overrides: Any) -> DeclarationInput:
    base = DeclarationInput(
        direction=TradeDirection.IMPORT,
        number=MRN_R,
        declaration_date=date(2026, 12, 3),
        customs_office="FR000690",
        value_basis="CIF",
        currency="EUR",
        value=Decimal("2500.00"),
        exchange_rate=Decimal("1"),
        base_value=Decimal("2500.00"),
        base_currency="EUR",
        data={
            "importer_eori": IMPORTER,
            "procedure_code": "4000",
            "additional_procedure_codes": "C07",
            "office_of_import": "FR000690",
            "representative_status": "2",
            "postponed_vat": True,
        },
        lines=(_line(1, TSHIRT, preference_code="100", quantity="500", supplementary_units="500"),),
    )
    return replace(base, **overrides)


def _run(
    d: DeclarationInput, code: str = "EU"
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], dict[str, object]]:
    issues, data, _ = validate_declaration(get_pack(code), _type(code), d)
    errors = [(i.field, i.code) for i in issues if i.severity is IssueSeverity.ERROR]
    warnings = [(i.field, i.code) for i in issues if i.severity is IssueSeverity.WARNING]
    return errors, warnings, data


# --------------------------------------------------------------------------------- AC1


def test_ac1_h1_schema() -> None:
    dtype = _type()
    assert dtype.schema is IMPORT_SCHEMA
    assert dtype.direction is TradeDirection.IMPORT
    errors, warnings, data = _run(_import())
    assert errors == []
    assert warnings == []
    assert data["importer_eori"] == IMPORTER
    assert data["procedure_code"] == "4000"
    # A declaration missing the importer EORI, the procedure or a line's TARIC code is refused.
    bare = _import(data={}, lines=(_line(1, TSHIRT, commodity_code=None),))
    errors, _, _ = _run(bare)
    assert ("data.importer_eori", "field_required") in errors
    assert ("data.procedure_code", "field_required") in errors
    assert ("lines.1.data.commodity_code", "field_required") in errors


@pytest.mark.parametrize(
    ("eori", "ok"),
    [
        ("FR12345678901", True),
        ("de123456789012345", True),
        ("XI123456789000", True),
        ("US12345678901", False),
        ("FR", False),
        ("FR1234567890123456", False),
    ],
)
def test_ac1_importer_eori_is_validated(eori: str, ok: bool) -> None:
    errors, _, _ = _run(_import(data={**_import().data, "importer_eori": eori}))
    assert (("data.importer_eori", "field_invalid") not in errors) is ok


@pytest.mark.parametrize(
    ("code", "clean"),
    [("4000", "4000"), ("40 00", "4000"), ("4071", "4071"), ("400", None), ("40000", None)],
)
def test_ac1_procedure_code_is_four_digits(code: str, clean: str | None) -> None:
    errors, _, data = _run(_import(data={**_import().data, "procedure_code": code}))
    if clean is None:
        assert ("data.procedure_code", "field_invalid") in errors
    else:
        assert errors == []
        assert data["procedure_code"] == clean


@pytest.mark.parametrize(
    ("taric", "ok"),
    [("6109100010", True), ("6109 10 00 10", True), ("61091000", False), ("610910001A", False)],
)
def test_ac1_lines_take_ten_digit_taric_codes(taric: str, ok: bool) -> None:
    line = _line(1, TSHIRT, commodity_code=taric)
    errors, _, _ = _run(_import(lines=(line,)))
    assert (("lines.1.data.commodity_code", "field_invalid") not in errors) is ok


def test_ac1_the_line_tariff_code_is_ten_digits_too() -> None:
    eight = LineInput(1, "Cotton T-shirts", "61091000", data={"commodity_code": TSHIRT})
    errors, _, _ = _run(_import(lines=(eight,)))
    assert ("lines.1.tariff_code", "tariff_code") in errors


@pytest.mark.parametrize(
    ("number", "refused"),
    [
        (MRN_R, False),
        (MRN_S, False),
        ("26DE123456789012A3", True),  # export only
        ("26DE123456789012T3", True),  # entry summary only
        ("26DE123456789012Q3", True),  # not a procedure letter
    ],
)
def test_ac1_mrn_carries_an_import_letter(number: str, refused: bool) -> None:
    errors, _, _ = _run(_import(number=number))
    assert (("number", "mrn_procedure_letter") in errors) is refused


def test_ac1_malformed_mrn_and_office_are_refused() -> None:
    errors, _, _ = _run(_import(number="26FR12345R", customs_office="FR69"))
    assert ("number", "number_format") in errors
    assert ("customs_office", "office_format") in errors


def test_ac1_optional_fields_keep_their_shapes() -> None:
    data = {
        **_import().data,
        "representative_status": "1",
        "office_of_import": "FR69",
        "additional_procedure_codes": "C0",
        "postponed_vat": "maybe",
    }
    line = _line(1, TSHIRT, preference_code="900", supplementary_units="-1")
    errors, _, _ = _run(_import(data=data, lines=(line,)))
    for field in (
        "data.representative_status",
        "data.office_of_import",
        "data.additional_procedure_codes",
        "data.postponed_vat",
        "lines.1.data.preference_code",
        "lines.1.data.supplementary_units",
    ):
        assert (field, "field_invalid") in errors, field


def test_ac1_warnings_for_unusual_procedure_office_and_taric() -> None:
    data = {**_import().data, "procedure_code": "5100", "office_of_import": "FR000700"}
    line = LineInput(1, "Watches", WATCH, data={"commodity_code": "9102120000"})
    errors, warnings, _ = _run(_import(data=data, lines=(line,)))
    assert errors == []
    assert set(warnings) == {
        ("data.procedure_code", "procedure_code_unusual"),
        ("data.office_of_import", "office_of_import_differs"),
        ("lines.1.data.commodity_code", "commodity_code_differs"),
    }


def test_ac1_events_and_facts() -> None:
    assert [(e.code, e.effect) for e in IMPORT_SCHEMA.events] == [
        ("release", CustomsEffect.CLEARED),
        ("amendment", CustomsEffect.AMENDED),
    ]
    assert IMPORT_SCHEMA.event("exit") is None
    released = facts_of(_type(), _import(), frozenset({CustomsEffect.CLEARED}))
    assert released == {"procedure_identifier": "R", "released": True, "postponed_vat": True}
    draft = facts_of(_type(), _import(number=None, data={}), frozenset())
    assert draft == {"procedure_identifier": None, "released": False, "postponed_vat": None}


def test_ac1_every_member_state_shares_the_h1_schema() -> None:
    for code in ("DE", "FR", "IT", "XI"):
        assert _type(code).schema is IMPORT_SCHEMA
    errors, _, _ = _run(_import(), "DE")
    assert errors == []


# --------------------------------------------------------------------------------- AC2


def _vat(pack: CountryPack, on: date | None = None) -> list[ImportLevy]:
    return [
        levy
        for rule in pack.customs_value
        for levy in rule.levies
        if levy.code == "IMPORT_VAT" and (on is None or levy.in_force(on))
    ]


def _own_rule(pack: CountryPack, on: date) -> CustomsValueRule:
    """The member state's own customs value row in force on `on` (the one with levies)."""
    rules = [
        r for r in pack.customs_value if r.member_state == pack.member_state and r.in_force(on)
    ]
    assert len(rules) == 1
    return rules[0]


def test_ac2_member_state_vat_rows() -> None:
    fr = _vat(get_pack("FR"))
    assert [(v.member_state, v.rate) for v in fr] == [("FR", Decimal(20))]
    assert [(v.member_state, v.rate) for v in _vat(get_pack("DE"))] == [("DE", Decimal(19))]
    assert [(v.member_state, v.rate) for v in _vat(get_pack("IT"))] == [("IT", Decimal(22))]
    # The EU pack lists every sourced member state's row with its member state.
    states = {v.member_state for v in _vat(EU)}
    assert states == EU_MEMBER_STATES
    assert all(r.member_state is not None for r in EU.customs_value if r.levies)


@pytest.mark.parametrize(
    ("code", "rate"),
    [("DE", "19"), ("FR", "20"), ("NL", "21"), ("IT", "22"), ("ES", "21"), ("PL", "23")],
)
def test_ac2_ticket_rates(code: str, rate: str) -> None:
    rule = _own_rule(get_pack(code), date(2026, 12, 4))
    assert [(lv.code, lv.base, lv.rate, lv.member_state) for lv in rule.levies] == [
        ("CUSTOMS_DUTY", (CUSTOMS_VALUE,), None, None),
        ("IMPORT_VAT", (CUSTOMS_VALUE, "CUSTOMS_DUTY"), Decimal(rate), code),
    ]
    assert rule.levies[1].recoverable is True
    assert rule.levies[0].recoverable is False


@pytest.mark.parametrize(
    ("code", "rate", "start"),
    [
        ("EE", "24", date(2025, 7, 1)),
        ("FI", "25.5", date(2024, 9, 1)),
        ("RO", "21", date(2025, 8, 1)),
        ("SK", "23", date(2025, 1, 1)),
    ],
)
def test_ac2_changed_rates_are_effective_dated(code: str, rate: str, start: date) -> None:
    pack = get_pack(code)
    (vat,) = _vat(pack)
    assert (vat.rate, vat.effective_from) == (Decimal(rate), start)
    assert _vat(pack, start) == [vat]
    assert _vat(pack, date.fromordinal(start.toordinal() - 1)) == []


@pytest.mark.parametrize(("code", "rate"), [("LU", "17"), ("DE", "19"), ("IE", "23"), ("FR", "20")])
def test_ac2_rates_without_a_sourced_start_begin_on_the_checked_date(code: str, rate: str) -> None:
    # 1 July 2025 is the earliest date these rates were checked (TEDB via the EPRS briefing);
    # earlier rates (e.g. LU's 2023 rate) are not loaded, so no member-state row applies then.
    pack = get_pack(code)
    (vat,) = _vat(pack)
    assert (vat.rate, vat.effective_from) == (Decimal(rate), date(2025, 7, 1))
    assert _vat(pack, date(2025, 6, 30)) == []
    assert _vat(pack, date(2023, 6, 1)) == []
    assert any("EPRS_BRI(2026)782613" in s for s in vat.provenance.sources)


def test_ac2_customs_value_on_returns_the_member_states_row() -> None:
    on = date(2026, 12, 4)
    fr = get_pack("FR").customs_value_on(on)
    assert fr is not None
    assert fr.member_state == "FR"
    assert [(lv.code, lv.rate) for lv in fr.levies] == [
        ("CUSTOMS_DUTY", None),
        ("IMPORT_VAT", Decimal(20)),
    ]
    # The EU pack keeps the union-wide row first; so does XI, which has no row of its own.
    assert EU.customs_value_on(on) == CUSTOMS_VALUE_RULES[0]
    assert get_pack("XI").customs_value_on(on) == CUSTOMS_VALUE_RULES[0]
    # Before a state's rows start, the union-wide row (no levies) answers, never a wrong rate.
    assert get_pack("LU").customs_value_on(date(2023, 6, 1)) == CUSTOMS_VALUE_RULES[0]
    lu = get_pack("LU").customs_value_on(date(2025, 7, 1))
    assert lu is not None
    assert [lv.rate for lv in lu.levies if lv.code == "IMPORT_VAT"] == [Decimal(17)]


def test_ac2_xi_gets_no_member_state_row() -> None:
    xi = get_pack("XI")
    assert _vat(xi) == []
    assert list(xi.customs_value) == list(CUSTOMS_VALUE_RULES)


def test_ac2_api_shape_of_a_member_state_row() -> None:
    from app.services.pack_facts import customs_value

    rule = _own_rule(get_pack("FR"), date(2026, 12, 4))
    read = customs_value(rule, date(2026, 12, 4))
    assert read.member_state == "FR"
    assert [(lv.code, lv.member_state) for lv in read.levies] == [
        ("CUSTOMS_DUTY", None),
        ("IMPORT_VAT", "FR"),
    ]
    assert read.status == "to_verify"


# --------------------------------------------------------------------------------- AC3


def _param(pack: CountryPack, key: str, on: date) -> PackParameter | None:
    return next(
        (
            p
            for p in pack.parameters
            if p.key == key
            and (p.effective_from is None or p.effective_from <= on)
            and (p.effective_to is None or on <= p.effective_to)
        ),
        None,
    )


def _flat_duty(
    pack: CountryPack, on: date, intrinsic_value: Decimal, items: Sequence[str]
) -> Decimal | None:
    """How import-core reads the parameters: EUR 3 per item (distinct tariff classification)
    for a consignment within the value limit, None when the duty doesn't apply."""
    per_item = _param(pack, "low_value_duty_per_item", on)
    limit = _param(pack, "low_value_duty_max_consignment", on)
    if per_item is None or limit is None or intrinsic_value > Decimal(limit.value):
        return None
    return Decimal(per_item.value) * len(set(items))


def test_ac3_low_value_flat_duty_dates_and_items() -> None:
    per_item, limit = (
        next(p for p in EU.parameters if p.key == key)
        for key in ("low_value_duty_per_item", "low_value_duty_max_consignment")
    )
    assert (per_item.value, per_item.effective_from) == ("3", date(2026, 7, 1))
    assert (limit.value, limit.effective_from) == ("150", date(2026, 7, 1))
    assert per_item.effective_to == limit.effective_to == date(2028, 7, 1)
    assert per_item.unit is not None
    assert "EUR" in per_item.unit
    assert "tariff classification" in (per_item.applies_to or "")
    on = date(2026, 8, 1)
    # 5 T-shirts: one tariff classification, EUR 3; a T-shirt and a watch: EUR 6.
    assert _flat_duty(EU, on, Decimal("60"), [TSHIRT] * 5) == Decimal(3)
    assert _flat_duty(EU, on, Decimal("120"), [TSHIRT, WATCH]) == Decimal(6)
    # Not before 1 July 2026, not above EUR 150.
    assert _flat_duty(EU, date(2026, 6, 30), Decimal("60"), [TSHIRT]) is None
    assert _flat_duty(EU, date(2026, 7, 1), Decimal("150"), [TSHIRT]) == Decimal(3)
    assert _flat_duty(EU, on, Decimal("150.01"), [TSHIRT]) is None
    assert _flat_duty(EU, date(2028, 7, 2), Decimal("60"), [TSHIRT]) is None


def test_ac3_member_states_carry_the_flat_duty() -> None:
    for code in ("DE", "FR", "XI"):
        keys = {p.key for p in get_pack(code).parameters}
        assert {p.key for p in LOW_VALUE_DUTY} <= keys
        assert _flat_duty(get_pack(code), date(2026, 8, 1), Decimal("120"), [TSHIRT, WATCH]) == 6


def test_ac3_flat_duty_parameters_are_to_verify_with_primary_sources() -> None:
    for p in LOW_VALUE_DUTY:
        assert p.verify is not None
        assert p.verify.startswith("Customs broker (EU)")
        assert any("2026/382" in s for s in p.sources)
        assert all(s.startswith("https://") and "read 2026-12-04" in s for s in p.sources)


# --------------------------------------------------------------------------------- AC4


def test_ac4_cbam_declarant() -> None:
    for code in ("EU", "DE", "FR"):
        found = next(r for r in get_pack(code).registration_types() if r.code == "CBAM_DECLARANT")
        assert found is CBAM_DECLARANT
    assert "50 tonnes" in CBAM_DECLARANT.hint
    assert CBAM_DECLARANT.name == "Authorised CBAM declarant"
    assert CBAM_DECLARANT.validate("  DE-CBAM-0001 ").ok
    assert not CBAM_DECLARANT.validate("   ").ok
    # IOSS is not a registration a B2B importer needs.
    assert all(r.code != "IOSS" for r in EU.registration_types())


# --------------------------------------------------------------------------------- AC5


def _pack_before_197(code: str, monkeypatch: pytest.MonkeyPatch) -> CountryPack:
    """The pack as it was before #197: the EU pack without this ticket's customs value rows,
    parameters and registration, specialised for `code` the way `get_pack` does it."""
    imported = {id(r) for r in IMPORT_CUSTOMS_VALUE_RULES}
    low_value = {p.key for p in LOW_VALUE_DUTY}
    before = replace(
        eu_pack.PACK,
        customs_value=tuple(r for r in eu_pack.PACK.customs_value if id(r) not in imported),
        parameters=tuple(p for p in eu_pack.PACK.parameters if p.key not in low_value),
        registrations=tuple(r for r in eu_pack.PACK.registrations if r is not CBAM_DECLARANT),
    )
    assert len(before.customs_value) == len(CUSTOMS_VALUE_RULES)
    if code == "EU":
        return before
    monkeypatch.setattr(eu_pack, "PACK", before)
    return eu_pack.for_member_state.__wrapped__(code)


def _keyed(pack: CountryPack) -> dict[str, PackFact]:
    return dict(pack.keyed_facts())


@pytest.mark.parametrize("code", ["EU", "DE", "FR", "IT", "EE", "GR", "XI"])
def test_ac5_contents_and_verified_unchanged(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    pack = get_pack(code)
    assert problems(pack) == []
    now = _keyed(pack)
    before = _keyed(_pack_before_197(code, monkeypatch))
    verified = {k: f for k, f in before.items() if f.status is FactStatus.VERIFIED}
    assert verified  # the comparison below is not vacuous
    # Every verified fact is still there under the same key with the same content, and every
    # fact before the change is unchanged; nothing verified was added.
    assert {k: now.get(k) for k in before} == before
    assert {k: f for k, f in now.items() if f.status is FactStatus.VERIFIED} == verified
    # Everything this ticket adds is to verify.
    added = {k: f for k, f in now.items() if k not in before}
    assert all(f.status is FactStatus.TO_VERIFY for f in added.values())
    if code in ("EU", "FR", "DE", "IT", "EE", "GR"):
        assert added


def test_ac5_every_import_datum_is_to_verify_with_dated_sources() -> None:
    for name, p in IMPORT_PROVENANCE.items():
        assert p.status is FactStatus.TO_VERIFY, name
        assert p.verify is not None, name
        assert p.verify.startswith(("Customs broker (EU)", "Tax adviser")), name
        assert all(s.startswith("https://") for s in p.sources), name
        assert any(READ_ON in s for s in p.sources), name
    for levy in IMPORT_VAT_LEVIES:
        assert levy.status is FactStatus.TO_VERIFY
        assert levy.provenance.verify is not None
        assert levy.provenance.verify.startswith(f"Tax adviser ({levy.member_state})")
        assert any("europa.eu/youreurope" in s for s in levy.provenance.sources)
    for rule in IMPORT_CUSTOMS_VALUE_RULES:
        duty = rule.levies[0]
        assert duty.code == "CUSTOMS_DUTY"
        # The duty's own sources: the Union Customs Code and the Common Customs Tariff.
        assert any("No 952/2013" in s and "art. 56" in s for s in duty.provenance.sources)
        assert any("No 2658/87" in s for s in duty.provenance.sources)
        assert all(s.startswith("https://") for s in duty.provenance.sources)


def test_ac5_new_keys_are_stable_and_unique() -> None:
    keys = [k for k, _ in EU.keyed_facts()]
    assert len(keys) == len(set(keys))
    assert {
        "customs_value:FR:2025-07-01..",
        "customs_value:FR:2025-07-01..:levy:IMPORT_VAT:FR:2025-07-01..",
        "customs_value:EE:2025-07-01..:levy:IMPORT_VAT:EE:2025-07-01..",
    } <= set(keys)


def test_ac5_schema_copy_reads_well() -> None:
    texts = [*IMPORT_SCHEMA.notes, IMPORT_SCHEMA.number_hint, IMPORT_SCHEMA.office_hint]
    texts += [f.label for f in (*IMPORT_SCHEMA.fields, *IMPORT_SCHEMA.line_fields)]
    texts += [f.hint for f in (*IMPORT_SCHEMA.fields, *IMPORT_SCHEMA.line_fields) if f.hint]
    texts += [e.name for e in IMPORT_SCHEMA.events]
    texts += [CBAM_DECLARANT.hint, *(p.label for p in LOW_VALUE_DUTY)]
    for text in texts:
        assert "agent" not in text.lower(), text
        assert "TODO" not in text, text
        assert text == text.strip()
