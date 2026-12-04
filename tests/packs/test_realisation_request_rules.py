"""Realisation request rules in the pack framework (ADR 0375): the dataclasses' checks, India's
rules (sources, access date, unverified), and the advisory limit checks for every measure."""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from app.packs.base import (
    RealisationRequestKind,
    RealisationRequestRule,
    RequestFacts,
    RequestInvoice,
    RequestLimit,
    RequestLimitMeasure,
    check_request,
    request_rule,
)
from app.packs.registry import get_pack

SRC = ("https://example.test/regulation",)
ON = date(2026, 12, 1)


def _limit(measure: RequestLimitMeasure, value: str, **kw: object) -> RequestLimit:
    money = measure in (RequestLimitMeasure.EXPORT_VALUE, RequestLimitMeasure.AMOUNT)
    defaults: dict[str, object] = {"currency": "USD"} if money else {}
    args: dict[str, object] = {"sources": SRC, **defaults, **kw}
    return RequestLimit(
        key=f"max_{measure.value}",
        label=f"Maximum {measure.value}",
        measure=measure,
        value=Decimal(value),
        **args,  # type: ignore[arg-type]
    )


def _rule(
    *limits: RequestLimit, kind: RealisationRequestKind = RealisationRequestKind.WRITE_OFF
) -> RealisationRequestRule:
    return RealisationRequestRule(kind=kind, authority="The bank", sources=SRC, limits=limits)


def _invoice(total: str, currency: str = "USD", **kw: object) -> RequestInvoice:
    return RequestInvoice(ref=f"INV-{total}", currency=currency, total=Decimal(total), **kw)  # type: ignore[arg-type]


def _facts(*invoices: RequestInvoice, **kw: object) -> RequestFacts:
    base: dict[str, object] = {"on": ON, "currency": "USD", "invoices": invoices}
    return RequestFacts(**{**base, **kw})  # type: ignore[arg-type]


# ---------------------------------------------------------------- dataclass checks


def test_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        _limit(RequestLimitMeasure.EXTENSION_MONTHS, "0")


def test_money_limit_needs_a_currency_and_others_none() -> None:
    with pytest.raises(ValueError, match="currency"):
        _limit(RequestLimitMeasure.AMOUNT, "10", currency=None)
    with pytest.raises(ValueError, match="currency"):
        _limit(RequestLimitMeasure.EXTENSION_MONTHS, "6", currency="USD")


def test_limit_window_and_sources_are_checked() -> None:
    with pytest.raises(ValueError, match="end before"):
        _limit(
            RequestLimitMeasure.EXTENSION_MONTHS,
            "6",
            effective_from=date(2026, 2, 1),
            effective_to=date(2026, 1, 1),
        )
    with pytest.raises(ValueError, match="sources"):
        _limit(RequestLimitMeasure.EXTENSION_MONTHS, "6", sources=())


def test_rule_needs_sources_and_unique_limit_keys() -> None:
    with pytest.raises(ValueError, match="sources"):
        RealisationRequestRule(kind=RealisationRequestKind.EXTENSION, authority="x", sources=())
    one = _limit(RequestLimitMeasure.EXTENSION_MONTHS, "6")
    with pytest.raises(ValueError, match="unique"):
        _rule(one, one)


@pytest.mark.parametrize(
    ("measure", "unit"),
    [
        (RequestLimitMeasure.EXTENSION_MONTHS, "months"),
        (RequestLimitMeasure.PERCENT_OF_EXPORT_VALUE, "percent"),
        (RequestLimitMeasure.EXPORT_VALUE, "USD"),
        (RequestLimitMeasure.AMOUNT, "USD"),
    ],
)
def test_limit_unit(measure: RequestLimitMeasure, unit: str) -> None:
    assert _limit(measure, "5").unit == unit


def test_limits_apply_within_their_window() -> None:
    limit = _limit(
        RequestLimitMeasure.EXTENSION_MONTHS,
        "6",
        effective_from=date(2026, 10, 1),
        effective_to=date(2026, 12, 31),
    )
    rule = _rule(limit)
    assert rule.limits_on(date(2026, 9, 30)) == ()
    assert rule.limits_on(date(2026, 10, 1)) == (limit,)
    assert rule.limits_on(date(2027, 1, 1)) == ()


def test_scheme_defaults_to_no_requests_and_request_rule_finds_by_kind() -> None:
    scheme = get_pack("IN").realisation
    assert scheme is not None
    bare = dataclasses.replace(scheme, requests=())
    assert request_rule(bare, RealisationRequestKind.EXTENSION) is None
    assert request_rule(None, RealisationRequestKind.EXTENSION) is None
    found = request_rule(scheme, RealisationRequestKind.REDUCTION)
    assert found is not None
    assert found.kind is RealisationRequestKind.REDUCTION


@pytest.mark.parametrize("code", ["US", "DE", "AE", "GB"])
def test_packs_without_rules_have_none(code: str) -> None:
    for kind in RealisationRequestKind:
        assert request_rule(get_pack(code).realisation, kind) is None


# ---------------------------------------------------------------- India's rules


def test_india_has_a_rule_for_each_kind_decided_by_the_ad_bank() -> None:
    scheme = get_pack("IN").realisation
    assert scheme is not None
    assert {r.kind for r in scheme.requests} == set(RealisationRequestKind)
    for rule in scheme.requests:
        assert rule.authority == "Authorised Dealer (AD) bank"
        assert rule.letter_template
        assert rule.required_documents


def test_every_india_datum_cites_rbi_with_an_access_date_and_is_unverified() -> None:
    scheme = get_pack("IN").realisation
    assert scheme is not None
    data: list[RealisationRequestRule | RequestLimit] = [*scheme.requests]
    data += [limit for rule in scheme.requests for limit in rule.limits]
    for datum in data:
        assert datum.sources
        assert all(s.startswith("https://rbi.org.in/") for s in datum.sources), datum
        assert datum.accessed_on == date(2026, 12, 3)
        assert datum.verified is False
        assert datum.verify


def test_india_carries_no_percentage_or_period_limit() -> None:
    """The 2026 regulations state none; nothing is guessed (ticket §2)."""
    scheme = get_pack("IN").realisation
    assert scheme is not None
    measures = {limit.measure for rule in scheme.requests for limit in rule.limits}
    assert measures == {RequestLimitMeasure.EXPORT_VALUE}
    extension = request_rule(scheme, RealisationRequestKind.EXTENSION)
    assert extension is not None
    assert extension.limits == ()


def test_india_declaration_threshold_is_ten_lakh_rupees_from_october_2026() -> None:
    rule = request_rule(get_pack("IN").realisation, RealisationRequestKind.WRITE_OFF)
    assert rule is not None
    (limit,) = rule.limits
    assert limit.value == Decimal(1_000_000)
    assert limit.currency == "INR"
    assert limit.effective_from == date(2026, 10, 1)
    assert rule.limits_on(date(2026, 9, 30)) == ()


def test_india_other_realisation_data_is_unchanged() -> None:
    scheme = get_pack("IN").realisation
    assert scheme is not None
    assert [s.code for s in scheme.stages] == [
        "payment_received",
        "bank_advice",
        "ebrc_filed",
        "ebrc_issued",
    ]
    assert scheme.certificate is not None
    assert scheme.deadline_months == 9


# ---------------------------------------------------------------- limit checks


def test_extension_months_above_limit_warns_with_whole_months() -> None:
    rule = _rule(
        _limit(RequestLimitMeasure.EXTENSION_MONTHS, "6"),
        kind=RealisationRequestKind.EXTENSION,
    )
    deadline = date(2026, 12, 31)
    within = _facts(current_deadline=deadline, requested_date=date(2027, 6, 30))
    assert check_request(rule, within) == []
    above = _facts(current_deadline=deadline, requested_date=date(2027, 7, 1))
    (finding,) = check_request(rule, above)
    assert finding.code == "above_pack_limit"
    assert finding.actual == Decimal(7)


def test_extension_month_ends_count_as_whole_months() -> None:
    rule = _rule(
        _limit(RequestLimitMeasure.EXTENSION_MONTHS, "1"),
        kind=RealisationRequestKind.EXTENSION,
    )
    facts = _facts(current_deadline=date(2027, 1, 31), requested_date=date(2027, 2, 28))
    assert check_request(rule, facts) == []


def test_extension_without_a_known_deadline_is_not_checked() -> None:
    rule = _rule(
        _limit(RequestLimitMeasure.EXTENSION_MONTHS, "6"),
        kind=RealisationRequestKind.EXTENSION,
    )
    (finding,) = check_request(rule, _facts(requested_date=date(2027, 6, 30)))
    assert finding.code == "limit_not_checked"
    # No date asked: nothing to compare.
    assert check_request(rule, _facts()) == []


def test_percent_of_export_value() -> None:
    rule = _rule(_limit(RequestLimitMeasure.PERCENT_OF_EXPORT_VALUE, "10"))
    invoices = (_invoice("600.00"), _invoice("400.00"))
    assert check_request(rule, _facts(*invoices, amount=Decimal("100.00"))) == []
    (finding,) = check_request(rule, _facts(*invoices, amount=Decimal("100.01")))
    assert finding.code == "above_pack_limit"
    assert finding.actual == Decimal("10.00")  # 10.001 % shown to two places
    assert check_request(rule, _facts(*invoices)) == []


def test_percent_with_no_value_is_not_checked() -> None:
    rule = _rule(_limit(RequestLimitMeasure.PERCENT_OF_EXPORT_VALUE, "10"))
    (finding,) = check_request(rule, _facts(amount=Decimal(5)))
    assert finding.code == "limit_not_checked"


def test_export_value_per_invoice_in_its_currency_or_at_its_booked_rate() -> None:
    rule = _rule(_limit(RequestLimitMeasure.EXPORT_VALUE, "1000000", currency="INR"))
    small = _invoice("900000.00", "INR")
    big = _invoice("1000000.01", "INR")
    converted = _invoice("12450.00", "USD", base_currency="INR", base_total=Decimal("1037085.00"))
    unknown = _invoice("12450.00", "USD")
    findings = check_request(rule, _facts(small, big, converted, unknown, amount=Decimal(1)))
    assert [(f.code, f.invoice_ref, f.actual) for f in findings] == [
        ("above_pack_limit", "INV-1000000.01", Decimal("1000000.01")),
        ("above_pack_limit", "INV-12450.00", Decimal("1037085.00")),
        ("limit_not_checked", "INV-12450.00", None),
    ]


def test_amount_limit_in_the_same_currency_only() -> None:
    rule = _rule(_limit(RequestLimitMeasure.AMOUNT, "500"))
    assert check_request(rule, _facts(amount=Decimal(500))) == []
    (finding,) = check_request(rule, _facts(amount=Decimal("500.01")))
    assert (finding.code, finding.actual) == ("above_pack_limit", Decimal("500.01"))
    (other,) = check_request(rule, _facts(amount=Decimal(1), currency="EUR"))
    assert other.code == "limit_not_checked"
    assert check_request(rule, _facts()) == []


def test_limits_out_of_force_are_ignored() -> None:
    rule = _rule(_limit(RequestLimitMeasure.AMOUNT, "1", effective_from=date(2027, 1, 1)))
    assert check_request(rule, _facts(amount=Decimal(100))) == []


def test_india_write_off_on_a_large_invoice_warns_with_the_rbi_source() -> None:
    rule = request_rule(get_pack("IN").realisation, RealisationRequestKind.WRITE_OFF)
    assert rule is not None
    facts = _facts(_invoice("1500000.00", "INR"), currency="INR", amount=Decimal(10))
    (finding,) = check_request(rule, facts)
    assert finding.code == "above_pack_limit"
    assert finding.limit.sources[0].startswith("https://rbi.org.in/")
