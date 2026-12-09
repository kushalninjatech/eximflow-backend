"""India: realisation periods by date and currency, the IRM scheme, published parameters
(ADR 0104, 0105), and the framework rules they rest on."""

from __future__ import annotations

import re
from datetime import date

import pytest

from app.packs.base import (
    CertificateFormat,
    CertificateParse,
    PackParameter,
    RealisationPeriod,
    RealisationScheme,
    RealisationStage,
    StageRecorder,
)
from app.packs.in_ import PACK as IN
from app.packs.registry import list_packs


@pytest.mark.parametrize(
    ("invoice_date", "currency", "months"),
    [
        (date(2025, 1, 15), "USD", 9),
        (date(2025, 11, 13), "USD", 9),
        (date(2025, 11, 14), "USD", 15),
        (date(2026, 6, 4), "EUR", 15),
        (date(2026, 6, 5), "USD", 9),
        (date(2026, 9, 30), "INR", 9),  # INR's own period starts with the 2026 Regulations
        (date(2026, 10, 1), "USD", 9),
        (date(2026, 10, 1), "INR", 12),
        (date(2027, 3, 31), "INR", 12),
        (date(2027, 3, 31), "GBP", 9),
    ],
)
def test_realisation_period_in_force_on_the_invoice_date(
    invoice_date: date, currency: str, months: int
) -> None:
    scheme = IN.realisation
    assert scheme is not None
    assert scheme.deadline_months_for(invoice_date, currency) == months


def test_periods_cite_rbi_and_flag_what_is_unverified() -> None:
    scheme = IN.realisation
    assert scheme is not None
    assert scheme.periods
    for period in scheme.periods:
        assert period.sources
        assert all(s.startswith("https://") and "rbi.org.in" in s for s in period.sources)
    assert any(p.verify for p in scheme.periods)


def test_periods_do_not_overlap_for_the_same_currency() -> None:
    scheme = IN.realisation
    assert scheme is not None
    for day in (date(2024, 1, 1), date(2025, 12, 1), date(2026, 7, 1), date(2026, 12, 1)):
        for currency in ("USD", "INR"):
            general = [p for p in scheme.periods if p.applies(day, currency) and not p.currency]
            assert len(general) <= 1


def test_the_certificate_completes_the_last_stage() -> None:
    scheme = IN.realisation
    assert scheme is not None
    assert scheme.certificate is not None
    assert scheme.certificate.completes_stage == scheme.stages[-1].code


def test_irm_scheme_shapes() -> None:
    r = IN.remittance
    assert r is not None
    assert r.short_name == "IRM"
    assert r.reference_pattern.fullmatch("49580B04E2396763PAY001")
    assert not r.reference_pattern.fullmatch("x" * 51)
    assert r.bank_code_pattern.fullmatch("SYNB0001234")
    assert not r.bank_code_pattern.fullmatch("SYNB1001234")
    assert r.branch_code_pattern.fullmatch("1234567")
    assert r.branch_code_pattern.fullmatch("12345678901234")
    assert not r.branch_code_pattern.fullmatch("12345678")
    assert r.purpose_pattern.fullmatch("P0102")


@pytest.mark.parametrize(
    ("code", "eligible"),
    [("P0102", True), ("P0103", True), ("P0104", True), ("P0109", True), ("P0101", False),
     ("P0108", False), ("P9999", False), (None, False)],
)  # fmt: skip
def test_purpose_codes_eligible_for_an_ebrc(code: str | None, eligible: bool) -> None:
    assert IN.remittance is not None
    assert IN.remittance.certificate_eligible(code) is eligible


def test_parameters_are_sourced() -> None:
    assert IN.parameters
    keys = [p.key for p in IN.parameters]
    assert len(keys) == len(set(keys))
    for p in IN.parameters:
        assert isinstance(p, PackParameter)
        assert p.sources
        assert p.label
        assert p.value


def test_other_packs_have_no_remittance_scheme_yet() -> None:
    for pack in list_packs():
        if pack.code != "IN":
            assert pack.remittance is None
            assert pack.realisation is None or pack.realisation.certificate is None


def _reader(headers: object, rows: object) -> CertificateParse:
    return CertificateParse((), ())


def test_a_certificate_must_complete_the_last_stage() -> None:
    stages = (
        RealisationStage("paid", "Paid", StageRecorder.PAYMENT),
        RealisationStage("certified", "Certified"),
    )
    RealisationScheme("x", stages, certificate=CertificateFormat("c", _reader, "certified"))
    with pytest.raises(ValueError, match="last realisation stage"):
        RealisationScheme("x", stages, certificate=CertificateFormat("c", _reader, "paid"))


def test_period_bounds_are_checked() -> None:
    with pytest.raises(ValueError, match="1-60"):
        RealisationPeriod(months=0, basis="x", sources=())
    with pytest.raises(ValueError, match="end before"):
        RealisationPeriod(
            months=9,
            basis="x",
            sources=(),
            effective_from=date(2026, 1, 2),
            effective_to=date(2026, 1, 1),
        )


def test_scheme_without_periods_uses_its_default() -> None:
    stages = (RealisationStage("paid", "Paid", StageRecorder.PAYMENT),)
    assert (
        RealisationScheme("x", stages, deadline_months=6).deadline_months_for(
            date(2026, 1, 1), "USD"
        )
        == 6
    )
    assert RealisationScheme("x", stages).deadline_months_for(date(2026, 1, 1), "USD") is None


def test_parameter_keys_look_like_keys() -> None:
    assert all(re.fullmatch(r"[a-z][a-z0-9_]+", p.key) for p in IN.parameters)
