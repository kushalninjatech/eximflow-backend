"""Canadian customs (#134): the CERS export declaration with its proof of report and the NDR
exemptions, the CARM Commercial Accounting Declaration due five business days after release, and
the customs value and import levies. All numbers are synthetic: 123456782 is 12345678 with its
Luhn check digit, AB1234... is the D20-1-1 Appendix D example shape."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.base import DeclarationType
from app.packs.ca import customs as ca_customs
from app.packs.ca.customs import (
    CAD_ACCOUNTING_DEADLINE,
    NDR_CODES,
    PROOF_OF_REPORT,
    PROVENANCE,
    declaration_required,
)
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    schema_for,
    validate_declaration,
)
from app.packs.facts import CUSTOMS_VALUE, DayCount, FactStatus, StartEvent, ValueBasis
from app.packs.registry import get_pack
from app.services.calendars import calendar_for, due_date
from tests.packs.pack_contents import problems

CA = get_pack("CA")
RM = "123456782RM0001"
POR = "AB123420261204101"  # authorization ID AB1234, 4 Dec 2026, sequence 101
TRANSACTION = "12345000000017"


def _type(code: str) -> DeclarationType:
    dtype = declaration_type(CA, code)
    assert dtype is not None
    return dtype


EXPORT = _type("EXPORT_DECLARATION")
CAD = _type("CAD")


def _export(**overrides: Any) -> DeclarationInput:
    base = DeclarationInput(
        direction=TradeDirection.EXPORT,
        number=None,
        declaration_date=None,
        value_basis="FOB",
        currency="CAD",
        value=Decimal("18500.00"),
        base_currency="CAD",
        base_value=Decimal("18500.00"),
        exchange_rate=Decimal("1"),
        data={
            "exporter_bn": RM,
            "destination_country": "US",
            "restricted": False,
            "ndr_code": "NDR1",
        },
        lines=(
            LineInput(
                1,
                "Maple syrup, grade A, 4 x 4 L cases",
                "17022000",
                Decimal("600"),
                "KGM",
                Decimal("18500.00"),
                {"hs_code": "1702.20.00", "value": "18500.00"},
            ),
        ),
    )
    return replace(base, **overrides)


def _with_data(d: DeclarationInput, **changes: Any) -> DeclarationInput:
    data = {k: v for k, v in {**d.data, **changes}.items() if v is not None}
    return replace(d, data=data)


def _cad(**overrides: Any) -> DeclarationInput:
    base = DeclarationInput(
        direction=TradeDirection.IMPORT,
        number=TRANSACTION,
        declaration_date=date(2026, 12, 8),
        value_basis="FOB",
        currency="USD",
        value=Decimal("10000.00"),
        exchange_rate=Decimal("1.40"),
        base_value=Decimal("14000.00"),
        base_currency="CAD",
        data={
            "transaction_number": TRANSACTION,
            "importer_rm": RM,
            "release_date": "2026-12-04",
        },
        lines=(
            LineInput(
                1,
                "Laptop computers",
                "8471300000",
                Decimal("20"),
                "NMB",
                Decimal("10000.00"),
                {"tariff_code": "8471.30.00.00", "customs_value": "14000.00", "duty_rate": "0"},
            ),
        ),
    )
    return replace(base, **overrides)


def _run(
    dtype: DeclarationType, d: DeclarationInput
) -> tuple[list[DeclarationIssue], list[DeclarationIssue]]:
    issues, _, _ = validate_declaration(CA, dtype, d)
    errors = [i for i in issues if i.severity is IssueSeverity.ERROR]
    warnings = [i for i in issues if i.severity is IssueSeverity.WARNING]
    return errors, warnings


def _codes(issues: list[DeclarationIssue]) -> set[str]:
    return {i.code for i in issues}


# --------------------------------------------------------------------------------- AC1


def test_ac1_ndr_to_us_not_required() -> None:
    """NDR1 to the US: not required, no proof of report needed. The same goods to Germany need
    a proof-of-report number before export."""
    to_us = _export()
    errors, warnings = _run(EXPORT, to_us)
    assert errors == []
    assert _codes(warnings) == {"declaration_not_required"}
    assert declaration_required(to_us) is False
    facts = facts_of(EXPORT, to_us, frozenset())
    assert facts["declaration_required"] is False
    assert facts["ndr_code"] == "NDR1"
    assert facts["proof_of_report"] is False

    to_de = _with_data(to_us, destination_country="DE")
    errors, _ = _run(EXPORT, to_de)
    assert [(e.field, e.code) for e in errors] == [("data.ndr_code", "proof_of_report_required")]
    assert "proof-of-report number" in errors[0].message
    assert declaration_required(to_de) is True
    assert facts_of(EXPORT, to_de, frozenset())["declaration_required"] is True

    # Without an NDR code, the export to Germany is a draft until the proof of report is in.
    draft = _with_data(to_us, destination_country="DE", ndr_code=None)
    errors, warnings = _run(EXPORT, draft)
    assert errors == []
    assert _codes(warnings) == {"proof_of_report_required"}
    reported = replace(draft, number=POR, declaration_date=date(2026, 12, 4))
    assert _run(EXPORT, reported) == ([], [])
    assert facts_of(EXPORT, reported, frozenset({CustomsEffect.CLEARED})) == {
        "declaration_required": True,
        "ndr_code": None,
        "proof_of_report": True,
        "reported": True,
        "exited": False,
    }


@pytest.mark.parametrize("destination", ["PR", "VI", "USA"])
def test_ndr1_covers_puerto_rico_and_virgin_islands(destination: str) -> None:
    d = _with_data(_export(), destination_country=destination)
    issues, data, _ = validate_declaration(CA, EXPORT, d)
    assert [i for i in issues if i.severity is IssueSeverity.ERROR] == []
    assert declaration_required(replace(d, data=data)) is False


def test_ndr1_needs_the_destination() -> None:
    errors, _ = _run(EXPORT, _with_data(_export(), destination_country=None))
    assert _codes(errors) == {"ndr_destination_required"}


def test_ndr_refused_for_restricted_goods() -> None:
    errors, _ = _run(EXPORT, _with_data(_export(), restricted=True, export_permit="EP-12345"))
    assert _codes(errors) == {"ndr_restricted_goods"}


@pytest.mark.parametrize(
    "code",
    ["NDR1", "NDR2", "NDR3", "NDR4", "NDR5", "NDR6", "NDR7", "NDR8", "NDR10", "NDR11", "NDR12",
     "NDR13", "NDR14", "NDR16"],
)  # fmt: skip
def test_non_restricted_ndr_codes_refused_for_restricted_goods_abroad(code: str) -> None:
    """D20-1-1 Appendix B words these codes for non-restricted goods only: restricted goods to
    Japan are reported in CERS with their permit."""
    d = _with_data(
        _export(), restricted=True, export_permit="EP-12345", destination_country="JP",
        ndr_code=code,
    )  # fmt: skip
    errors, _ = _run(EXPORT, d)
    assert [(e.field, e.code) for e in errors if e.code == "ndr_restricted_goods"] == [
        ("data.ndr_code", "ndr_restricted_goods")
    ]
    assert "proof-of-report number" in next(
        e.message for e in errors if e.code == "ndr_restricted_goods"
    )
    assert declaration_required(d) is True
    assert facts_of(EXPORT, d, frozenset())["declaration_required"] is True


@pytest.mark.parametrize("code", ["NDR9", "NDR15"])
def test_ndr_codes_open_to_restricted_goods(code: str) -> None:
    """NDR9 (a visiting force's arms) and NDR15 (its National Defence part) may cover restricted
    goods."""
    d = _with_data(
        _export(), restricted=True, export_permit="EP-12345", destination_country="JP",
        ndr_code=code,
    )  # fmt: skip
    errors, warnings = _run(EXPORT, d)
    assert errors == []
    assert _codes(warnings) == {"declaration_not_required"}
    assert declaration_required(d) is False


def test_restricted_goods_to_us_with_an_ndr_code_point_to_the_permit() -> None:
    """Para. 12: restricted goods to the US need their permit, not a declaration; a non-restricted
    NDR code is still the wrong code, and the message says so without asking for CERS."""
    d = _with_data(_export(), restricted=True, export_permit="EP-12345", ndr_code="NDR1")
    errors, _ = _run(EXPORT, d)
    assert _codes(errors) == {"ndr_restricted_goods"}
    assert "export permit" in errors[0].message
    assert "CERS" not in errors[0].message
    assert "proof-of-report" not in errors[0].message
    assert declaration_required(d) is False
    assert facts_of(EXPORT, d, frozenset())["declaration_required"] is False


def test_restricted_goods_to_us_need_their_permit_not_a_declaration() -> None:
    d = _with_data(_export(), ndr_code=None, restricted=True)
    errors, warnings = _run(EXPORT, d)
    assert errors == []
    assert _codes(warnings) == {"declaration_not_required", "export_permit_required"}
    assert declaration_required(d) is False
    with_permit = _with_data(d, export_permit="GEP-12")
    assert _codes(_run(EXPORT, with_permit)[1]) == {"declaration_not_required"}
    # To another country, restricted goods are reported with their permit.
    to_jp = _with_data(with_permit, destination_country="JP")
    assert declaration_required(to_jp) is True
    assert _codes(_run(EXPORT, to_jp)[1]) == {"proof_of_report_required"}


@pytest.mark.parametrize(
    ("value", "currency", "base_value", "expected"),
    [
        (Decimal("1999.99"), "CAD", Decimal("1999.99"), set()),
        (Decimal("2000.00"), "CAD", Decimal("2000.00"), {"proof_of_report_required"}),
        (Decimal("1400.00"), "USD", Decimal("1960.00"), set()),
        (Decimal("1500.00"), "USD", Decimal("2100.00"), {"proof_of_report_required"}),
    ],
)
def test_ndr2_low_value_threshold(
    value: Decimal, currency: str, base_value: Decimal, expected: set[str]
) -> None:
    d = _with_data(
        replace(
            _export(),
            value=value,
            currency=currency,
            base_value=base_value,
            exchange_rate=(base_value / value).quantize(Decimal("0.0001")),
            lines=(),
        ),
        ndr_code="NDR2",
        destination_country="JP",
    )
    errors, _ = _run(EXPORT, d)
    assert _codes(errors) == expected
    assert declaration_required(d) is bool(expected)


@pytest.mark.parametrize(
    ("value", "currency", "base_value", "base_currency"),
    [
        (None, None, None, "CAD"),  # no value at all
        (Decimal("1000.00"), "USD", Decimal("1000.00"), "USD"),  # no Canadian-dollar value
    ],
)
def test_ndr2_without_a_cad_value_asks_for_it(
    value: Decimal | None, currency: str | None, base_value: Decimal | None, base_currency: str
) -> None:
    """The CAD 2,000 condition can't be checked: the export isn't marked exempt."""
    d = _with_data(
        replace(
            _export(),
            value=value,
            currency=currency,
            base_value=base_value,
            base_currency=base_currency,
            exchange_rate=None if value is None else Decimal("1"),
            lines=(),
        ),
        ndr_code="NDR2",
    )
    errors, warnings = _run(EXPORT, d)
    assert errors == []
    assert _codes(warnings) == {"ndr_value_unknown"}
    assert declaration_required(d) is True
    facts = facts_of(EXPORT, d, frozenset())
    assert facts["declaration_required"] is True
    assert facts["ndr_code"] is None


def test_ndr_with_a_proof_of_report_warns() -> None:
    d = replace(_export(), number=POR, declaration_date=date(2026, 12, 4))
    assert _codes(_run(EXPORT, d)[1]) == {"ndr_with_proof_of_report"}


def test_ndr_codes_are_the_sixteen_of_appendix_b() -> None:
    assert list(NDR_CODES) == [f"NDR{n}" for n in range(1, 17)]
    errors, _ = _run(EXPORT, _with_data(_export(), ndr_code="NDR17"))
    assert [(e.field, e.code) for e in errors] == [("data.ndr_code", "field_invalid")]


# --------------------------------------------------------------------------------- AC2


@pytest.mark.parametrize(
    "number",
    [
        "AB1234202003201",
        "AB12342020032010",
        "AB123420200320100",
        "AB123420200320101",
        "AB12342020032012345678901",  # 11-digit sequence: 25 characters
        POR,
        "RC123420121012345",  # G7 EDI: authorization ID, year and month, 5-digit sequence
        "RC123420121099999",  # G7 EDI: the sequence isn't a day
        "SUM1234",  # Summary Reporting Program ID
        "SUM1234AB1234202612",  # SRP monthly CERS report: SRP ID, authorization ID, YYYYMM
    ],
)
def test_ac2_proof_of_report_shape(number: str) -> None:
    """The D20-1-1 Appendix D examples pass; anything else is refused."""
    d = _with_data(
        replace(_export(), number=number, declaration_date=date(2026, 12, 4)), ndr_code=None
    )
    assert _run(EXPORT, d) == ([], [])


@pytest.mark.parametrize(
    "number",
    [
        "1234567",  # an Indian shipping bill
        "AB12342020032",  # no sequence number
        "AB123420200320123456789012",  # 12-digit sequence: 26 characters
        "A12345202003201",  # authorization ID is 2 letters + 4 digits
        "ab123420200320101",  # lower case
        "26DE123456789012A3",  # an EU MRN
        "SUM123",  # SRP ID is SUM + 4 digits
        "SUM1234AB123420261",  # monthly SRP report: YYYYMM cut short
        "SUM1234AB12342026121",  # 20 characters
        "SUM12342026AB123412",  # parts out of order
    ],
)
def test_ac2_proof_of_report_shape_refused(number: str) -> None:
    d = _with_data(
        replace(_export(), number=number, declaration_date=date(2026, 12, 4)), ndr_code=None
    )
    errors, _ = _run(EXPORT, d)
    assert [(e.field, e.code) for e in errors] == [("number", "number_format")]
    assert "Proof of report number" in errors[0].message


def test_proof_of_report_with_no_date_warns() -> None:
    d = _with_data(
        replace(_export(), number="AB123420261340101", declaration_date=date(2026, 12, 4)),
        ndr_code=None,
    )
    assert _codes(_run(EXPORT, d)[1]) == {"proof_of_report_date"}


def test_summary_report_with_no_month_warns() -> None:
    d = _with_data(
        replace(_export(), number="SUM1234AB1234202613", declaration_date=date(2026, 12, 4)),
        ndr_code=None,
    )
    assert _codes(_run(EXPORT, d)[1]) == {"proof_of_report_date"}


def test_proof_of_report_pattern_constant() -> None:
    assert PROOF_OF_REPORT == r"[A-Z]{2}\d{4}\d{8}\d{1,11}|SUM\d{4}(?:[A-Z]{2}\d{4}\d{6})?"
    assert schema_for(EXPORT).number_label == "Proof of report number"


def test_export_fields_normalise() -> None:
    d = _with_data(_export(), exporter_bn=" 123456782rm0001 ", destination_country="usa")
    issues, data, lines = validate_declaration(CA, EXPORT, d)
    assert [i for i in issues if i.severity is IssueSeverity.ERROR] == []
    assert data["exporter_bn"] == RM
    assert data["destination_country"] == "US"
    assert lines[0]["hs_code"] == "17022000"


def test_export_refuses_a_program_account_other_than_rm() -> None:
    errors, _ = _run(EXPORT, _with_data(_export(), exporter_bn="123456782RT0001"))
    assert [(e.field, e.code) for e in errors] == [("data.exporter_bn", "field_invalid")]


def test_export_line_needs_eight_digit_classification() -> None:
    d = replace(
        _export(),
        lines=(LineInput(1, "Maple syrup", None, data={"hs_code": "1702200000"}),),
    )
    errors, _ = _run(EXPORT, d)
    assert [(e.field, e.code) for e in errors] == [("lines.1.data.hs_code", "field_invalid")]


def test_export_hs_code_differs_from_tariff_code_warns() -> None:
    d = replace(
        _export(),
        lines=(LineInput(1, "Maple syrup", "17022000", data={"hs_code": "17029000"}),),
    )
    assert "hs_code_differs" in _codes(_run(EXPORT, d)[1])


def test_export_events() -> None:
    schema = schema_for(EXPORT)
    reported = schema.event("reported")
    assert reported is not None
    assert reported.effect is CustomsEffect.CLEARED
    assert reported.ref_required
    exited = schema.event("exited")
    assert exited is not None
    assert exited.effect is CustomsEffect.EXITED
    amendment = schema.event("amendment")
    assert amendment is not None
    assert amendment.effect is CustomsEffect.AMENDED


# --------------------------------------------------------------------------------- AC3


def test_ac3_cad_requires_rm_and_10_digits() -> None:
    assert _run(CAD, _cad()) == ([], [])

    no_rm = _cad(data={"transaction_number": TRANSACTION, "release_date": "2026-12-04"})
    errors, _ = _run(CAD, no_rm)
    assert [(e.field, e.code) for e in errors] == [("data.importer_rm", "field_required")]

    for wrong in ("123456782", "123456782RT0001", "123456782RM001", "12345678RM0001"):
        errors, _ = _run(CAD, _cad(data={**_cad().data, "importer_rm": wrong}))
        assert [(e.field, e.code) for e in errors] == [("data.importer_rm", "field_invalid")]

    for short in ("84713000", "847130000", "84713000001"):
        line = LineInput(1, "Laptops", None, data={"tariff_code": short})
        errors, _ = _run(CAD, _cad(lines=(line,)))
        assert [(e.field, e.code) for e in errors] == [
            ("lines.1.data.tariff_code", "field_invalid")
        ]

    no_code = LineInput(1, "Laptops", None, data={"customs_value": "14000.00"})
    errors, _ = _run(CAD, _cad(lines=(no_code,)))
    assert [(e.field, e.code) for e in errors] == [("lines.1.data.tariff_code", "field_required")]

    # The line's own tariff code is checked against the pack's 10-digit import tariff too.
    generic = LineInput(1, "Laptops", "84713000", data={"tariff_code": "8471300000"})
    errors, _ = _run(CAD, _cad(lines=(generic,)))
    assert [(e.field, e.code) for e in errors] == [("lines.1.tariff_code", "tariff_code")]


def test_cad_normalises_rm_and_classification() -> None:
    issues, data, lines = validate_declaration(CA, CAD, _cad())
    assert issues == ()
    assert data["importer_rm"] == RM
    assert lines[0]["tariff_code"] == "8471300000"
    assert lines[0]["customs_value"] == "14000.00"


def test_cad_transaction_number() -> None:
    errors, _ = _run(CAD, _cad(number="1234500000001", declaration_date=date(2026, 12, 8)))
    assert [(e.field, e.code) for e in errors] == [("number", "number_format")]
    differs = _cad(data={**_cad().data, "transaction_number": "12345000000025"})
    errors, _ = _run(CAD, differs)
    assert [(e.field, e.code) for e in errors] == [
        ("data.transaction_number", "transaction_number_differs")
    ]
    assert schema_for(CAD).number_label == "Transaction number"


def test_cad_without_lines_warns() -> None:
    errors, warnings = _run(CAD, _cad(lines=()))
    assert errors == []
    assert [(w.field, w.code) for w in warnings] == [("lines", "cad_lines_required")]


def test_cad_warnings() -> None:
    line = LineInput(
        1, "Laptops", "8471300000", data={"tariff_code": "8471490000", "duty_rate": "150"}
    )
    late = _cad(lines=(line,), data={**_cad().data, "release_date": "2026-12-09"})
    _, warnings = _run(CAD, late)
    assert _codes(warnings) == {
        "tariff_code_differs",
        "duty_rate_unusual",
        "release_after_accounting",
    }


def test_cad_events_and_facts() -> None:
    schema = schema_for(CAD)
    released = schema.event("released")
    assert released is not None
    assert released.effect is CustomsEffect.CLEARED
    accounted = schema.event("accounted")
    assert accounted is not None
    assert accounted.name == "CAD accepted"
    assert accounted.ref_required
    assert accounted.effect is CustomsEffect.EXITED
    amendment = schema.event("amendment")
    assert amendment is not None
    assert amendment.effect is CustomsEffect.AMENDED
    assert facts_of(CAD, _cad(), frozenset({CustomsEffect.CLEARED})) == {
        "release_date": "2026-12-04",
        "released": True,
        "accounted": False,
    }


def test_declaration_types_keep_their_codes() -> None:
    assert [(d.code, d.direction, d.system) for d in CA.declarations] == [
        ("EXPORT_DECLARATION", TradeDirection.EXPORT, "CERS"),
        ("CAD", TradeDirection.IMPORT, "CARM"),
    ]
    assert EXPORT.schema is ca_customs.EXPORT_DECLARATION
    assert CAD.schema is ca_customs.CAD


# --------------------------------------------------------------------------------- AC4


@pytest.mark.parametrize(
    ("released", "due"),
    [
        (date(2026, 12, 4), date(2026, 12, 11)),  # Friday: the ticket's example, weekends only
        (date(2026, 12, 24), date(2027, 1, 4)),  # Christmas Day and New Year's Day shift it
        (date(2026, 6, 30), date(2026, 7, 8)),  # Canada Day
        (date(2026, 12, 7), date(2026, 12, 14)),
        # Saturday: the first business day (Mon 7) counts as day 1. AMPS C288 doesn't say whether
        # it is day 0 (due Mon 14); CA-CAD-DEADLINE keeps this earlier count to_verify.
        (date(2026, 12, 5), date(2026, 12, 11)),
    ],
)
def test_ac4_cad_five_business_days(released: date, due: date) -> None:
    assert CAD_ACCOUNTING_DEADLINE.days == 5
    assert CAD_ACCOUNTING_DEADLINE.day_count is DayCount.WORKING
    assert CAD_ACCOUNTING_DEADLINE.start is StartEvent.CUSTOMS_CLEARANCE
    calendar = calendar_for("CA", released)
    assert calendar.calendar_known
    assert due_date(CAD_ACCOUNTING_DEADLINE, released, calendar) == due


def test_cad_deadline_is_to_verify() -> None:
    provenance = PROVENANCE["cad_deadline"]
    assert provenance.status is FactStatus.TO_VERIFY
    assert any("SOR-86-1062" in s for s in provenance.sources)


# --------------------------------------------------------------------------------- AC5


def test_ac5_value_levies_contents() -> None:
    value = CA.customs_value_on(date(2026, 12, 4))
    assert value is not None
    assert value.basis is ValueBasis.FOB
    assert value.status is FactStatus.TO_VERIFY
    levies = {levy.code: levy for levy in value.levies}
    assert list(levies) == ["DUTY", "SIMA", "EXCISE", "EXCISE_TAX", "GST"]
    assert levies["DUTY"].base == (CUSTOMS_VALUE,)
    assert levies["DUTY"].rate is None
    gst = levies["GST"]
    assert gst.rate == Decimal("5")
    assert gst.base == (CUSTOMS_VALUE, "DUTY", "SIMA", "EXCISE", "EXCISE_TAX")
    for fact in (value, *value.levies):
        assert fact.status is FactStatus.TO_VERIFY
        assert fact.provenance.verify
        assert fact.provenance.verify.startswith("Customs broker (Canada)")
        assert all("read 2026-12-04" in s for s in fact.provenance.sources)
        assert all(s.startswith("https://") for s in fact.provenance.sources)
    assert problems(CA) == []


def test_ac5_schema_provenance_to_verify() -> None:
    assert set(PROVENANCE) == {
        "proof_of_report",
        "ndr_codes",
        "restricted_goods",
        "export_lines",
        "export_events",
        "transaction_number",
        "cad_fields",
        "cad_deadline",
    }
    for provenance in PROVENANCE.values():
        assert provenance.status is FactStatus.TO_VERIFY
        assert provenance.verify
        assert provenance.verify.startswith("Customs broker (Canada)")
        assert all(s.startswith("https://") and "read 2026-12-04" in s for s in provenance.sources)


def test_ac5_advance_filings_unchanged() -> None:
    """CERS and eManifest stay as they were; the CAD deadline counts forward from release, which
    an advance filing (hours before a transport event) can't state."""
    assert [f.code for f in CA.advance_filings] == ["ACI_EMANIFEST", "CERS"]


def test_no_agent_in_ca_customs_text() -> None:
    texts: list[str] = []
    for dtype in CA.declarations:
        schema = schema_for(dtype)
        texts += [dtype.name, *schema.notes, schema.number_label, schema.number_hint]
        for spec in (*schema.fields, *schema.line_fields):
            texts += [spec.label, spec.hint, *(label for _, label in spec.choices)]
        texts += [e.name for e in schema.events]
    assert texts
    assert not [t for t in texts if "agent" in t.lower()]
