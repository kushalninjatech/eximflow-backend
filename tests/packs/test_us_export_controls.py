"""US EAR regime and EEI reporting (#497, ADR 0454): the EAR as the US pack's export-control
regime, the AESTIR Appendix F codes of 23 November 2026, the licence number / symbol / value
fields, the $2,500 test per origin (15 CFR 30.37(a), owner option C) and the 15 CFR 758.1(b)
cases that need EEI whatever the value. Hermetic."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.packs.base import DeclarationType
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    validate_declaration,
)
from app.packs.facts import FactStatus
from app.packs.registry import get_pack
from app.packs.us import customs, export_controls
from scripts import verify_report as vr
from tests.packs import pack_contents

US = get_pack("US")
TODAY = date(2026, 12, 5)
ITN = "X20261201123456"
CHEMICAL = "2914110000"
GOVINFO = "https://www.govinfo.gov/content/pkg/CFR-2026-"


def _eei_type() -> DeclarationType:
    found = declaration_type(US, "EEI")
    assert found is not None
    return found


EEI = _eei_type()


def _line(n: int, value: str, schedule_b: str = CHEMICAL, **data: Any) -> LineInput:
    return LineInput(
        n,
        "Synthetic article",
        None,
        Decimal("10"),
        "KGM",
        Decimal(value),
        {"schedule_b": schedule_b, "value_usd": value, "origin": "D", **data},
    )


def _eei(*lines: LineInput, number: str | None = None, **data: Any) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.EXPORT,
        number=number,
        declaration_date=date(2026, 12, 1) if number else None,
        customs_office="5301",
        value_basis="FOB",
        currency="USD",
        base_currency="USD",
        data={"destination_country": "DE", "usppi_ein": "12-3456789", **data},
        lines=lines,
    )


def _issues(d: DeclarationInput) -> tuple[DeclarationIssue, ...]:
    issues, _, _ = validate_declaration(US, EEI, d)
    return issues


def _errors(d: DeclarationInput) -> set[tuple[str, str]]:
    return {(i.field, i.code) for i in _issues(d) if i.severity is IssueSeverity.ERROR}


def _warnings(d: DeclarationInput) -> set[tuple[str, str]]:
    return {(i.field, i.code) for i in _issues(d) if i.severity is IssueSeverity.WARNING}


def _codes(d: DeclarationInput) -> set[str]:
    return {code for _, code in _errors(d)}


# ------------------------------------------------------------------------------------- AC1


def test_ac1_us_pack_declares_the_ear_regime() -> None:
    regime = US.export_control_regime("EAR", TODAY)
    assert regime is not None
    assert regime is export_controls.EAR
    assert regime.authority == "BIS"
    assert regime.not_listed_code == "EAR99"
    assert regime.legend_treatment == "DESTINATION_CONTROL_STATEMENT"
    for listed in ("5A002", "3A090.a", "0A501.a", "9A515.x"):
        assert regime.is_listed_code(listed), listed
    for not_listed in ("EAR99", "5Z002", "5A0021"):
        assert not regime.is_listed_code(not_listed), not_listed
    assert regime.accepts("EAR99")
    assert regime.status is FactStatus.TO_VERIFY
    assert regime.provenance.verify
    assert regime.provenance.sources
    assert all(
        s.startswith(GOVINFO) or "federalregister.gov" in s for s in regime.provenance.sources
    )
    assert {"LVS", "GBS", "STA", "VEU", "UVEU", "NVEU", "SPP"} <= set(regime.general_licences)
    assert len(regime.list_version) <= 120
    assert pack_contents.problems(US) == []
    # The DCS treatment the regime prints is the verified one of facts.py.
    assert any(t.code == "DESTINATION_CONTROL_STATEMENT" for t in US.tax_treatments)


# ------------------------------------------------------------------------------------- AC2


def test_ac2_appendix_f_november_2026_codes() -> None:
    codes = {code for code, _ in customs.LICENCE_CODES}
    new = {"C73", "C74", "C75", "C76", "C77", "C78", "C79", "C80", "VDC", "VDS", "VDO"}
    earlier = {
        "C30", "C33", "C35", "C36", "C38", "C40", "C41", "C42", "C43", "C44", "C45", "C46",
        "C50", "C51", "C53", "C54", "C57", "C58", "C59", "C60", "C62", "C63", "C64", "C65",
        "C66", "C67", "C68", "C69", "C70", "C71", "C72", "N01", "N02", "SAG", "SAU", "SCA",
        "SGB", "S00", "S05", "S61", "S73", "S85", "S94", "T10", "T11", "T12", "OPA", "E01",
    }  # fmt: skip
    assert new <= codes
    assert earlier <= codes
    for code in ("C73", "C74", "C75", "C76", "C77", "C78", "C79", "C80"):
        assert code in customs.ECCN_REQUIRED
        line = _line(1, "100.00", licence_code=code, licence_number="H1234", licence_value_usd="1")
        assert ("lines.1.data.eccn", "eccn_required") in _errors(_eei(line, number=ITN)), code
    vdc = _eei(_line(1, "100.00", licence_code="VDC"), number=ITN)
    assert ("lines.1.data.eccn", "eccn_required") not in _errors(vdc)
    assert "2026-11/aestir_appendix_f_20261123" in customs.AESTIR_F
    assert "23 November 2026" in customs.AESTIR_F


# ------------------------------------------------------------------------------------- AC3


def test_ac3_licence_number_symbol_and_value() -> None:
    def errors(**data: Any) -> set[tuple[str, str]]:
        return _errors(_eei(_line(1, "100.00", **data), number=ITN))

    assert ("lines.1.data.licence_number", "licence_number_required") in errors(
        licence_code="C30", eccn="3A090", licence_value_usd="100.00"
    )
    assert ("lines.1.data.licence_number", "licence_symbol_mismatch") in errors(
        licence_code="C35", eccn="3A001", licence_number="GBS"
    )
    for given in ({}, {"licence_number": "LVS"}, {"licence_number": "lvs"}):
        assert not {c for _, c in errors(licence_code="C35", eccn="3A001", **given)} & {
            "licence_symbol_mismatch",
            "licence_number_required",
        }, given
    assert ("lines.1.data.licence_value_usd", "licence_value_required") in errors(
        licence_code="C80", licence_number="D987654", eccn="5A002"
    )
    assert ("lines.1.data.licence_value_usd", "licence_value_required") in errors(
        licence_code="S94", licence_number="GB-B-ACD"
    )
    assert ("lines.1.data.licence_value_usd", "licence_value_required") not in errors(
        licence_code="C80", licence_number="D987654", eccn="5A002", licence_value_usd="5000"
    )
    # A zero value is no licence value (#500 draws it down); the schema rejects the rest.
    assert ("lines.1.data.licence_value_usd", "licence_value_required") in errors(
        licence_code="C80", licence_number="D987654", eccn="5A002", licence_value_usd="0"
    )
    for bad in ("-5000", "NaN", "lots"):
        found = errors(
            licence_code="C80", licence_number="D987654", eccn="5A002", licence_value_usd=bad
        )
        assert any(field == "lines.1.data.licence_value_usd" for field, _ in found), bad
    assert errors(licence_code="C33", licence_number="NLR", eccn="EAR99") == set()
    assert customs.authorisation({"licence_code": "C33"}) == "NLR"
    assert customs.authorisation({"licence_code": "C30", "licence_number": "D123456"}) == "D123456"
    assert customs.authorisation({"licence_code": "C30"}) is None
    assert {"C30", "C67", "C80", "S05", "S61", "S73", "S85", "S94", "T12"} <= (
        customs.LICENCE_VALUE_REQUIRED
    )
    specs = {spec.key for spec in customs.EEI_LINE_FIELDS}
    assert {"licence_number", "licence_value_usd"} <= specs
    assert "unverified_list_party" in {spec.key for spec in customs.EEI_FIELDS}


# ------------------------------------------------------------------------------------- AC4


def test_ac4_low_value_test_per_origin() -> None:
    assert customs.LOW_VALUE_BY_ORIGIN is True
    split = _eei(
        _line(1, "1500.00", licence_code="C33"),
        _line(2, "1500.00", licence_code="C33", origin="F"),
    )
    assert _errors(split) == set()
    assert facts_of(EEI, split, frozenset())["eei_required"] is False
    domestic_over = _eei(
        _line(1, "2600.00", licence_code="C33"),
        _line(2, "100.00", licence_code="C33", origin="F"),
    )
    assert {c for c in _errors(domestic_over) if c[1] == "itn_required"} == {
        ("lines.1.data.value_usd", "itn_required")
    }
    assert facts_of(EEI, domestic_over, frozenset())["eei_required"] is True
    same_origin = _eei(
        _line(1, "1500.00", licence_code="C33"), _line(2, "1100.00", licence_code="C33")
    )
    assert ("lines.1.data.value_usd", "itn_required") in _errors(same_origin)
    keys = set(customs.schedule_b_totals(split))
    assert keys == {(CHEMICAL, "D"), (CHEMICAL, "F")}


def test_ac4b_combined_origins_over_the_limit_is_an_information_note() -> None:
    both = _eei(
        _line(1, "2000.00", licence_code="C33"),
        _line(2, "2000.00", licence_code="C33", origin="F"),
    )
    assert _errors(both) == set()
    notes = [i for i in _issues(both) if i.code == "eei_optional_combined_over_threshold"]
    assert len(notes) == 1
    [note] = notes
    assert note.severity is IssueSeverity.WARNING  # the shape has no "info" severity
    assert note.field == "lines.1.data.value_usd"
    assert "30.37(a)" in note.message
    assert "no EEI filing is required" in note.message
    assert "may still file" in note.message
    assert facts_of(EEI, both, frozenset())["eei_required"] is False
    # D over the limit on its own: EEI for the D line only, no information note.
    domestic_over = _eei(
        _line(1, "2600.00", licence_code="C33"),
        _line(2, "100.00", licence_code="C33", origin="F"),
    )
    assert [(i.field, i.code) for i in _issues(domestic_over) if i.code == "itn_required"] == [
        ("lines.1.data.value_usd", "itn_required")
    ]
    codes = {i.code for i in _issues(domestic_over)}
    assert "eei_optional_combined_over_threshold" not in codes
    # Each origin and the combined total within the limit: no note.
    small = _eei(
        _line(1, "1000.00", licence_code="C33"),
        _line(2, "1000.00", licence_code="C33", origin="F"),
    )
    assert "eei_optional_combined_over_threshold" not in {i.code for i in _issues(small)}
    # With an ITN recorded the filing is done: no note.
    filed = _eei(
        _line(1, "2000.00", licence_code="C33", eccn="EAR99"),
        _line(2, "2000.00", licence_code="C33", origin="F", eccn="EAR99"),
        number=ITN,
    )
    assert "eei_optional_combined_over_threshold" not in {i.code for i in _issues(filed)}
    # The note is per Schedule B number: another number over the limit doesn't hide it.
    mixed = _eei(
        _line(1, "2000.00", licence_code="C33"),
        _line(2, "2000.00", licence_code="C33", origin="F"),
        _line(3, "3000.00", "8471300100", licence_code="C33"),
    )
    assert ("lines.3.data.value_usd", "itn_required") in _errors(mixed)
    mixed_notes = [i for i in _issues(mixed) if i.code == "eei_optional_combined_over_threshold"]
    assert [i.field for i in mixed_notes] == ["lines.1.data.value_usd"]
    # A licensed line needs EEI whatever the value: no note.
    licensed = _eei(
        _line(1, "2000.00", licence_code="C33"),
        _line(2, "2000.00", licence_code="C33", origin="F"),
        _line(3, "100.00", "8471300100", licence_code="C32"),
    )
    assert "eei_optional_combined_over_threshold" not in {i.code for i in _issues(licensed)}


# ------------------------------------------------------------------------------------- AC5

_CASES: list[tuple[str, dict[str, Any], dict[str, Any], str | None]] = [
    # (id, line data, declaration data, expected itn_required_ear path)
    *[
        (f"e1_e2_{c}", {"eccn": "EAR99"}, {"destination_country": c}, "data.destination_country")
        for c in ("CU", "IR", "KP", "SY")
    ],
    *[
        (f"ccl_to_{c}", {"eccn": "5A992"}, {"destination_country": c}, "lines.1.data.eccn")
        for c in ("CN", "HK", "RU", "VE")
    ],
    (
        "9x515_to_canada",
        {"eccn": "9A515"},
        {"destination_country": "CA", "exemption_citation": "30.36"},
        "lines.1.data.eccn",
    ),
    (
        "600_series_to_canada",
        {"eccn": "0A606"},
        {"destination_country": "CA", "exemption_citation": "30.36"},
        "lines.1.data.eccn",
    ),
    ("firearm_0a506", {"eccn": "0A506"}, {}, "lines.1.data.eccn"),
    ("unverified_list", {"eccn": "EAR99"}, {"unverified_list_party": True}, None),
]


@pytest.mark.parametrize(("line_data", "data", "path"), [c[1:] for c in _CASES],
                         ids=[c[0] for c in _CASES])  # fmt: skip
def test_ac5_ear_reporting_cases(line_data: dict[str, Any], data: dict[str, Any],
                                 path: str | None) -> None:  # fmt: skip
    d = _eei(_line(1, "100.00", licence_code="C33", **line_data), **data)
    expected = path or "data.unverified_list_party"
    assert (expected, "itn_required_ear") in _errors(d)
    found = facts_of(EEI, d, frozenset())
    assert found["eei_required"] is True
    assert found["ear_reporting"] is True
    assert customs.ear_reporting_reasons(d)
    # With an ITN there is never an itn_required_ear error.
    filed = _eei(_line(1, "100.00", licence_code="C33", **line_data), number=ITN, **{
        k: v for k, v in data.items() if k != "exemption_citation"
    })  # fmt: skip
    assert "itn_required_ear" not in _codes(filed)


def test_ac5_waivers_and_exceptions() -> None:
    def ear_errors(line: dict[str, Any], **data: Any) -> set[tuple[str, str]]:
        d = _eei(_line(1, "100.00", licence_code=line.pop("licence_code", "C33"), **line), **data)
        return {e for e in _errors(d) if e[1] == "itn_required_ear"}

    # E:1/E:2 waived only by 30.37(y).
    assert (
        ear_errors({"eccn": "EAR99"}, destination_country="CU", exemption_citation="30.37(y)")
        == set()
    )
    assert ear_errors({"eccn": "EAR99"}, destination_country="CU", exemption_citation="30.37(q)")
    # EAR99 to China is no CCL item; 30.40(a) waives a CCL item.
    assert ear_errors({"eccn": "EAR99"}, destination_country="CN") == set()
    assert (
        ear_errors({"eccn": "5A992"}, destination_country="CN", exemption_citation="30.40(a)")
        == set()
    )
    assert ear_errors({"eccn": "5A992"}, destination_country="DE") == set()
    # .y 600-series under C60 (DY6) is outside (b)(3).
    assert ear_errors({"eccn": "9A515", "licence_code": "C60"}, destination_country="CA",
                      exemption_citation="30.36") == set()  # fmt: skip
    # 0A501 only warns; under BAG (C45) neither.
    d = _eei(_line(1, "100.00", licence_code="C33", eccn="0A501"))
    assert "itn_required_ear" not in _codes(d)
    assert ("lines.1.data.eccn", "ear_reporting_check") in _warnings(d)
    for eccn in ("0A501", "0A506"):
        bag = _eei(_line(1, "100.00", licence_code="C45", eccn=eccn), number=ITN)
        unfiled = _eei(_line(1, "100.00", licence_code="C45", eccn=eccn))
        assert "itn_required_ear" not in _codes(unfiled), eccn
        assert ("lines.1.data.eccn", "ear_reporting_check") not in _warnings(bag), eccn
        assert ("lines.1.data.eccn", "ear_reporting_check") not in _warnings(unfiled), eccn
    # Nothing EAR-related: no reasons, no fact.
    plain = _eei(_line(1, "100.00", licence_code="C33", eccn="EAR99"))
    assert customs.ear_reporting_reasons(plain) == []
    assert facts_of(EEI, plain, frozenset())["ear_reporting"] is False
    assert facts_of(EEI, plain, frozenset())["eei_required"] is False
    # The rule runs after the Canada rule.
    names = [rule.__name__ for rule in EEI.schema.rules] if EEI.schema else []
    assert names.index("ear_reporting_rule") == names.index("canada_rule") + 1


# ------------------------------------------------------------------------------------- AC6


@pytest.mark.parametrize("country", ["CN", "HK", "RU", "VE"])
def test_ac6_eccn_on_nlr_lines(country: str) -> None:
    missing = _eei(_line(1, "100.00", licence_code="C33"), number=ITN, destination_country=country)
    assert ("lines.1.data.eccn", "eccn_required") in _errors(missing)
    ear99 = _eei(
        _line(1, "100.00", licence_code="C33", eccn="EAR99"),
        number=ITN,
        destination_country=country,
    )
    assert _errors(ear99) == set()
    elsewhere = _eei(_line(1, "100.00", licence_code="C33"), number=ITN, destination_country="DE")
    assert ("lines.1.data.eccn", "eccn_required") not in _errors(elsewhere)
    assert ("lines.1.data.eccn", "eccn_if_controlled") in _warnings(elsewhere)


# ------------------------------------------------------------------------------------- AC7


def test_ac7_govinfo_sources_and_register() -> None:
    for name in ("FTR_30_1", "FTR_30_2", "FTR_30_6", "FTR_30_7", "FTR_30_36", "FTR_30_37",
                 "FTR_APPENDIX_B", "EAR_758_1", "EAR_740_SUPP1"):  # fmt: skip
        value = getattr(customs, name)
        assert value.startswith(GOVINFO), name
        assert "CFR 2026 ed., read 2026-12-05" in value, name
    source = Path(customs.__file__).read_text(encoding="utf-8")
    assert not re.search(r"ecfr\.gov[^\s\"]*title-15", source)
    assert "ecfr.gov" not in Path(export_controls.__file__).read_text(encoding="utf-8")
    for name, provenance in customs.PROVENANCE.items():
        assert provenance.status is FactStatus.TO_VERIFY, name
    assert {"ear_reporting", "licence_authority", "low_value_exemption"} <= set(customs.PROVENANCE)
    assert export_controls.EAR.status is FactStatus.TO_VERIFY
    _, result, report = vr.build(vr.ROOT)
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == report
    register = vr.load_register(vr.ROOT / vr.REGISTER)
    ids = {item.id for item in register.items}
    assert {"US-EAR-REGIME", "US-EAR-REPORTING", "US-EEI-LICENCE-AUTHORITY",
            "US-EAR-REPORTING-GAPS"} <= ids  # fmt: skip
    anchored = {a.data for item in register.items for a in item.anchors if getattr(a, "data", None)}
    assert "pack:US:export_control_regime:EAR" in anchored
