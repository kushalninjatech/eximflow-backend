"""India GST invoicing facts (#346): Rule 46 endorsement, dated IRN scope, invoice serial rule.

The earlier IRN phases were restated on the verified row from the primary notifications
(Notification 13/2020-Central Tax as amended by 61/2020, 70/2020, 88/2020, 05/2021, 01/2022,
17/2022 and 10/2023), on the owner decision of PR #486. Assertions are `>=` / `in`: later tickets
add more phases, notes and sources.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.numbering import DEFAULT_SERIES, render
from app.packs.facts import EInvoicePhase, EInvoiceScheme, FactStatus, NumberingRule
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
        assert phase is not None and phase.threshold == threshold, day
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
