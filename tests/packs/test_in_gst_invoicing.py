"""India GST invoicing facts (#346): Rule 46 endorsement, dated IRN scope, invoice serial rule.

The earlier IRN phases were restated on the verified row from the primary notifications
(Notification 13/2020-Central Tax as amended by 61/2020, 70/2020, 88/2020, 05/2021, 01/2022,
17/2022 and 10/2023), on the owner decision of PR #486. Assertions are `>=` / `in`: later tickets
add more phases, notes and sources.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.constants import TradeDirection
from app.core.numbering import DEFAULT_SERIES, render
from app.packs.base import DeclarationFacts
from app.packs.facts import (
    EInvoicePhase,
    EInvoiceScheme,
    FactStatus,
    NumberingRule,
    StartEvent,
)
from app.packs.in_.facts import IGST_LEGEND, LUT_LEGEND, RULE_46
from app.packs.registry import get_pack

NOTIFICATION_10_2023 = "https://gstcouncil.gov.in/sites/default/files/2024-05/10ct_eng.pdf"
CRORE = Decimal("10000000")


def _irn() -> EInvoiceScheme:
    scheme = get_pack("IN").e_invoice_scheme("IRN")
    assert scheme is not None
    return scheme


def _phase_on(scheme: EInvoiceScheme, day: date) -> EInvoicePhase | None:
    """The phase in force on `day`: the last one that starts on or before it."""
    in_force = [p for p in scheme.phases if p.starts <= day]
    return in_force[-1] if in_force else None


def _in_scope(scheme: EInvoiceScheme, day: date, turnover: Decimal) -> bool:
    phase = _phase_on(scheme, day)
    return phase is not None and phase.threshold is not None and turnover > phase.threshold


def _ci_rule() -> NumberingRule:
    rules = [r for r in get_pack("IN").numbering if r.document == "CI"]
    assert rules
    return rules[0]


def test_ac2_einvoice_scope_dated() -> None:
    scheme = _irn()
    starts = [p.starts for p in scheme.phases]
    assert starts == sorted(starts)
    assert len(set(starts)) == len(starts)

    on_aug = _phase_on(scheme, date(2023, 8, 1))
    assert on_aug is not None
    assert on_aug.threshold == 5 * CRORE
    assert on_aug.currency == "INR"
    assert not _in_scope(scheme, date(2023, 8, 1), Decimal("4.9") * CRORE)
    assert _in_scope(scheme, date(2023, 8, 1), Decimal("5.1") * CRORE)

    on_jul = _phase_on(scheme, date(2023, 7, 31))
    assert on_jul is not None
    assert on_jul.threshold == 10 * CRORE
    assert not _in_scope(scheme, date(2023, 7, 31), Decimal("5.1") * CRORE)

    first = _phase_on(scheme, date(2020, 10, 1))
    assert first is not None
    assert first.threshold == 500 * CRORE
    assert scheme.required_from == date(2020, 10, 1)
    assert _phase_on(scheme, date(2020, 9, 30)) is None
    assert not _in_scope(scheme, date(2020, 9, 30), 1000 * CRORE)

    # The intermediate phases, as the notifications set them.
    expected = {
        date(2021, 1, 1): 100 * CRORE,
        date(2021, 4, 1): 50 * CRORE,
        date(2022, 4, 1): 20 * CRORE,
        date(2022, 10, 1): 10 * CRORE,
    }
    for day, threshold in expected.items():
        phase = _phase_on(scheme, day)
        assert phase is not None, day
        assert phase.threshold == threshold, day
        assert "exports" in phase.scope, day

    assert scheme.status is FactStatus.VERIFIED
    assert NOTIFICATION_10_2023 in scheme.provenance.sources
    assert any("notfctn-88-central-tax" in s for s in scheme.provenance.sources)


def test_ac3_invoice_serial_rule() -> None:
    rule = _ci_rule()
    assert rule.allows("INV/26-27/0001")
    assert rule.allows("A" * 16)
    assert rule.allows("ab-12/CD-34/5678")
    assert not rule.allows("A" * 17)
    assert not rule.allows("INV 0001")
    assert not rule.allows("INV#0001")
    assert not rule.allows("INV_0001")
    assert not rule.allows("")
    assert rule.max_length == 16

    template, _reset = DEFAULT_SERIES["invoice"]
    for seq in (1, 9999):
        number = render(template, seq, date(2026, 12, 9), 4)
        assert rule.allows(number), number

    assert rule.status is FactStatus.TO_VERIFY
    assert any("taxinformation.cbic.gov.in" in s for s in rule.provenance.sources)

    # FY uniqueness: invoice numbers are unique per tenant for all time (stricter than per FY).
    from app.models.payments import Invoice

    indexes = [
        arg
        for arg in Invoice.__table_args__
        if getattr(arg, "name", None) == "uq_invoices_tenant_ref"
    ]
    assert indexes
    assert indexes[0].unique
    assert [c.name for c in indexes[0].columns] == ["tenant_id", "ref"]


def test_ac1_endorsement_by_lut() -> None:
    pack = get_pack("IN")
    lut = pack.tax_treatment("EXPORT_LUT")
    igst = pack.tax_treatment("EXPORT_IGST_PAID")
    assert lut is not None
    assert igst is not None
    assert lut.legend == LUT_LEGEND
    assert lut.required_registrations == ("LUT",)
    assert igst.legend == IGST_LEGEND
    for legend in (LUT_LEGEND, IGST_LEGEND):
        assert "SUPPLY MEANT FOR EXPORT" in legend
    assert LUT_LEGEND.endswith("WITHOUT PAYMENT OF INTEGRATED TAX")
    assert IGST_LEGEND.endswith("ON PAYMENT OF INTEGRATED TAX")
    assert RULE_46 in lut.provenance.sources
    assert RULE_46 in igst.provenance.sources

    declarations = {d.code: d for d in pack.document_declarations}
    on_payment = declarations["in.ci.export_on_payment_of_igst"]
    under_lut = declarations["in.ci.export_under_lut"]
    assert on_payment.when is not None
    without = DeclarationFacts(document_type="CI", trade_direction=TradeDirection.EXPORT)
    with_lut = DeclarationFacts(
        document_type="CI",
        trade_direction=TradeDirection.EXPORT,
        registrations={"LUT": "AD240326000001X"},
    )
    assert on_payment.when(without) is True
    assert on_payment.when(with_lut) is False
    for declaration in (on_payment, under_lut):
        assert RULE_46 in declaration.sources, declaration.code


def test_ac4_lut_window_and_retention() -> None:
    pack = get_pack("IN")
    records = [r for r in pack.retention if r.code == "GST_RECORDS"]
    assert records
    assert records[0].years == 6
    assert records[0].start is StartEvent.ANNUAL_RETURN_DUE
    assert records[0].status is FactStatus.VERIFIED

    lut = pack.tax_treatment("EXPORT_LUT")
    assert lut is not None
    assert lut.evidence is not None
    deadline = lut.evidence.deadline
    assert deadline is not None
    assert deadline.months == 3
    assert deadline.start is StartEvent.INVOICE_DATE


def test_ac5_register_sources() -> None:
    from scripts import verify_report as vr

    register, result, rendered = vr.build()
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == rendered
    items = {item.id: item for item in register.items}
    official = ("gstcouncil.gov.in", "cbic", "gst.gov.in")
    for code in (
        "IN-RULE46-ENDORSEMENT",
        "IN-LUT-ARN",
        "IN-GSTIN-SPECIAL",
        "IN-INVOICE-SERIAL",
        "IN-RECORD-RETENTION",
    ):
        assert code in items, code
        source = items[code].source
        assert "https://" in source, code
        assert any(host in source for host in official), code
    assert "financial year" in items["IN-INVOICE-SERIAL"].assumed
    # The 30-day IRP limit could not be read on an official page: TODO plus register entry.
    assert "IN-EINVOICE-30-DAY" in items
    text = (vr.ROOT / "app/packs/in_/facts.py").read_text(encoding="utf-8")
    assert "the IRP 30-day reporting limit" in text
