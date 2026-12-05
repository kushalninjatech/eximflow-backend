"""Retention per record type (ADR 0282): the longest applicable rule wins, the default applies
when none does, and a start the product can't compute is assumed, never silently."""

from __future__ import annotations

import dataclasses
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES, CountryPack, RecordRetention
from app.packs.facts import RetentionRule, StartEvent, to_verify
from app.packs.registry import get_pack
from app.services.retention import (
    DEFAULT_BASIS,
    RecordDates,
    RetentionDecision,
    decide,
    latest,
    retained_types,
)
from app.services.retention.dates import add_years
from app.services.retention.rules import basis_of, candidates

GLOBAL = get_pack(None)
SRC = to_verify("synthetic test row", what="nothing: a synthetic test row")
JUNE = date(2026, 6, 15)
CAL = RecordDates()  # calendar fiscal year, no trade dates held


def rule(
    code: str, years: int, start: StartEvent = StartEvent.ISSUE, **kw: object
) -> RetentionRule:
    kw.setdefault("document_types", ("CI",))
    return RetentionRule(
        code=code,
        name=f"{code} records",
        years=years,
        start=start,
        legal_basis="synthetic",
        provenance=SRC,
        **kw,  # type: ignore[arg-type]
    )


def pack(code: str, *rules: RetentionRule, member_state: str | None = None) -> CountryPack:
    return dataclasses.replace(
        GLOBAL, code=code, retention=rules, member_state=member_state, record_retention=None
    )


# ----------------------------------------------------------------------------------- AC1


def test_ac1_the_longest_of_two_rules_covering_ci_wins() -> None:
    p = pack("XA", rule("SHORT", 5), rule("LONG", 8))
    got = decide("CI", TradeDirection.EXPORT, JUNE, [p], CAL)
    assert got == RetentionDecision(date(2034, 6, 15), "XA:LONG", False)


def test_ac1_longest_is_by_end_date_not_by_list_order() -> None:
    # Six years from the end of the fiscal year (April-March) outlast six years from issue.
    p = pack(
        "XA",
        rule("SIX_FROM_ISSUE", 6),
        rule("SIX_FROM_FY", 6, StartEvent.END_OF_FISCAL_YEAR),
    )
    fy_april = RecordDates(fiscal_year_start_month=4)
    got = decide("CI", None, date(2026, 6, 15), [p], fy_april)
    assert got == RetentionDecision(date(2033, 3, 31), "XA:SIX_FROM_FY", False)


def test_ac1_rules_across_packs_compete() -> None:
    entity = pack("XA", rule("BOOKS", 6, StartEvent.END_OF_CALENDAR_YEAR))
    declaration = pack(
        "XB", rule("CUSTOMS", 10, StartEvent.END_OF_CALENDAR_YEAR, document_types=("CUSTOMS_DEC",))
    )
    assert decide("CUSTOMS_DEC", None, JUNE, [entity, declaration], CAL).basis == "XB:CUSTOMS"
    assert decide("CI", None, JUNE, [entity, declaration], CAL).basis == "XA:BOOKS"


def test_ac1_the_direction_filter() -> None:
    p = pack(
        "XA",
        rule("EXPORT_DOCS", 3, direction=TradeDirection.EXPORT),
        rule("IMPORT_DOCS", 5, direction=TradeDirection.IMPORT),
    )
    assert decide("CI", TradeDirection.EXPORT, JUNE, [p], CAL).basis == "XA:EXPORT_DOCS"
    assert decide("CI", TradeDirection.IMPORT, JUNE, [p], CAL).basis == "XA:IMPORT_DOCS"
    # Direction unknown: both rules apply and the longer one wins (never kept too short).
    assert decide("CI", None, JUNE, [p], CAL).basis == "XA:IMPORT_DOCS"


def test_ac1_a_rule_of_the_other_direction_never_applies() -> None:
    p = pack("XA", rule("IMPORT_ONLY", 9, direction=TradeDirection.IMPORT))
    assert decide("CI", TradeDirection.EXPORT, JUNE, [p], CAL).basis == DEFAULT_BASIS


def test_ac1_effective_dates_are_read_on_the_record_date() -> None:
    p = pack(
        "XA",
        rule("OLD", 12, effective_to=date(2025, 12, 31)),
        rule("NEW", 6, effective_from=date(2026, 1, 1)),
    )
    assert decide("CI", None, date(2025, 12, 31), [p], CAL).basis == "XA:OLD"
    assert decide("CI", None, date(2026, 1, 1), [p], CAL).basis == "XA:NEW"
    ended = pack("XA", rule("ENDED", 12, effective_to=date(2020, 1, 1)))
    assert decide("CI", None, JUNE, [ended], CAL).basis == DEFAULT_BASIS


def test_ac1_only_rules_listing_the_type_apply() -> None:
    p = pack("XA", rule("BL_ONLY", 12, document_types=("BL",)), rule("BOOKS", 4, document_types=()))
    assert decide("CI", None, JUNE, [p], CAL).basis == DEFAULT_BASIS
    assert decide("BL", None, JUNE, [p], CAL).basis == "XA:BL_ONLY"


def test_ac1_a_tie_prefers_an_exact_start_then_the_basis() -> None:
    # Both end 2034-12-31: 8 years from the end of the calendar year (exact) and 8 years from an
    # assumed end of the (calendar) fiscal year.
    p = pack(
        "XA",
        rule("Z_ASSUMED", 8, StartEvent.TIME_OF_SUPPLY),
        rule("Y_EXACT", 8, StartEvent.END_OF_CALENDAR_YEAR),
    )
    got = decide("CI", None, JUNE, [p], CAL)
    assert got == RetentionDecision(date(2034, 12, 31), "XA:Y_EXACT", False)


def test_the_same_pack_twice_counts_once() -> None:
    p = pack("XA", rule("BOOKS", 6))
    assert len(candidates("CI", None, JUNE, [p, p], CAL)) == 1


def test_basis_names_pack_rule_and_member_state() -> None:
    member = rule("ACCOUNTING_VOUCHERS", 8, member_state="DE")
    assert basis_of(pack("EU", member, member_state="DE"), member) == "EU:ACCOUNTING_VOUCHERS:DE"
    union = rule("CUSTOMS_DOCUMENTS", 3)
    assert basis_of(pack("EU", union), union) == "EU:CUSTOMS_DOCUMENTS"


# ----------------------------------------------------------------------------------- AC2


@pytest.mark.parametrize("packs", [[], [GLOBAL], [pack("XA")]])
def test_ac2_no_applicable_rule_keeps_ten_years_from_the_end_of_the_calendar_year(
    packs: list[CountryPack],
) -> None:
    got = decide("CI", TradeDirection.EXPORT, JUNE, packs, CAL)
    assert got == RetentionDecision(date(2036, 12, 31), "default", False)


def test_ac2_the_default_counts_from_the_record_year_whatever_the_fiscal_year() -> None:
    got = decide("BL", None, date(2027, 1, 2), [], RecordDates(fiscal_year_start_month=4))
    assert got.retain_until == date(2037, 12, 31)


def test_ac2_a_shorter_rule_still_beats_the_default() -> None:
    # The default is for records no rule covers; an applicable rule is the law.
    p = pack("XA", rule("THREE", 3, StartEvent.END_OF_CALENDAR_YEAR))
    assert decide("CI", None, JUNE, [p], CAL) == RetentionDecision(
        date(2029, 12, 31), "XA:THREE", False
    )


# ----------------------------------------------------------------------------------- AC3

# Events at or around the record's own date: assumed at the end of its fiscal year.
AT_RECORD_EVENTS = (StartEvent.TIME_OF_SUPPLY, StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT)
# Events that come after the record's period: assumed a year after the end of its fiscal year.
LATER_EVENTS = (
    StartEvent.ANNUAL_RETURN_DUE,
    StartEvent.FILING_DEADLINE,
    StartEvent.END_OF_TAX_YEAR,
    StartEvent.TRANSACTION_END,
    StartEvent.CLAIM_PAYMENT,
)


@pytest.mark.parametrize("event", AT_RECORD_EVENTS)
@pytest.mark.parametrize(
    ("fy_start", "record", "fy_end", "until"),
    [
        (1, date(2026, 6, 15), date(2026, 12, 31), date(2032, 12, 31)),
        (4, date(2026, 6, 15), date(2027, 3, 31), date(2033, 3, 31)),
        (4, date(2027, 2, 10), date(2027, 3, 31), date(2033, 3, 31)),
        (7, date(2026, 6, 30), date(2026, 6, 30), date(2032, 6, 30)),
        (3, date(2027, 7, 1), date(2028, 2, 29), date(2034, 2, 28)),
    ],
)
def test_ac3_a_start_the_product_cant_compute_is_assumed_at_the_fiscal_year_end(
    event: StartEvent, fy_start: int, record: date, fy_end: date, until: date
) -> None:
    p = pack("XA", rule("TAX", 6, event))
    got = decide("CI", None, record, [p], RecordDates(fiscal_year_start_month=fy_start))
    assert got == RetentionDecision(until, "XA:TAX", True)
    assert got.retain_until > fy_end  # still a date, never earlier than the fiscal year's end


@pytest.mark.parametrize("event", LATER_EVENTS)
@pytest.mark.parametrize(
    ("fy_start", "record", "until"),
    [
        (1, date(2026, 6, 15), date(2033, 12, 31)),
        (4, date(2026, 6, 15), date(2034, 3, 31)),
        (4, date(2027, 2, 10), date(2034, 3, 31)),
        (7, date(2026, 6, 30), date(2033, 6, 30)),
        (3, date(2027, 7, 1), date(2035, 2, 28)),
    ],
)
def test_ac3_an_event_after_the_period_is_assumed_a_year_after_the_fiscal_year_end(
    event: StartEvent, fy_start: int, record: date, until: date
) -> None:
    # The annual return, a filing deadline, the end of the tax year, the end of the transaction
    # and a claim's payment all come after the fiscal year closes: starting at the close would
    # end the period before the law allows.
    p = pack("XA", rule("TAX", 6, event))
    got = decide("CI", None, record, [p], RecordDates(fiscal_year_start_month=fy_start))
    assert got == RetentionDecision(until, "XA:TAX", True)


@pytest.mark.parametrize(
    ("record", "fy_start", "filing_deadline"),
    [
        # KR corporate tax: 5 years from the filing deadline, 3 months after an April-March FY.
        (date(2026, 6, 1), 4, date(2027, 6, 30)),
        # IN GST: 72 months from the annual return due on 31 December after the FY close.
        (date(2026, 6, 1), 4, date(2027, 12, 31)),
        # A calendar-year filer with a return due 4 months after the year end.
        (date(2026, 6, 1), 1, date(2027, 4, 30)),
    ],
)
def test_ac3_an_assumed_later_start_is_never_before_the_real_event(
    record: date, fy_start: int, filing_deadline: date
) -> None:
    p = pack("XA", rule("TAX", 5, StartEvent.FILING_DEADLINE))
    got = decide("CI", None, record, [p], RecordDates(fiscal_year_start_month=fy_start))
    assert got.start_assumed
    assert got.retain_until >= add_years(filing_deadline, 5)


def test_ac3_an_assumed_start_is_never_before_a_trade_date_held_for_the_record() -> None:
    p = pack("XA", rule("TRANSACTION", 5, StartEvent.TRANSACTION_END))
    # Exported more than a year after the record's fiscal year closed.
    facts = RecordDates(exported_on=date(2028, 2, 3))
    got = decide("CI", None, date(2026, 11, 20), [p], facts)
    assert got == RetentionDecision(date(2033, 2, 3), "XA:TRANSACTION", True)
    at_record = pack("XA", rule("SUPPLY", 5, StartEvent.TIME_OF_SUPPLY))
    got = decide(
        "CI", None, date(2026, 11, 20), [at_record], RecordDates(exported_on=date(2027, 2, 3))
    )
    assert got == RetentionDecision(date(2032, 2, 3), "XA:SUPPLY", True)


@pytest.mark.parametrize(
    ("event", "field"),
    [
        (StartEvent.EXPORT, "exported_on"),
        (StartEvent.IMPORT_ENTRY, "import_entry_on"),
        (StartEvent.CUSTOMS_CLEARANCE, "cleared_on"),
        (StartEvent.DECLARATION_ACCEPTANCE, "declaration_accepted_on"),
    ],
)
def test_ac3_customs_events_are_exact_when_the_date_is_held_and_assumed_otherwise(
    event: StartEvent, field: str
) -> None:
    p = pack("XA", rule("CUSTOMS", 5, event))
    held = RecordDates(**{field: date(2026, 7, 2)})  # type: ignore[arg-type]
    assert decide("CI", None, JUNE, [p], held) == RetentionDecision(
        date(2031, 7, 2), "XA:CUSTOMS", False
    )
    # Not held: the goods may leave or enter in the next fiscal year, so a year after its end.
    missing = decide("CI", None, JUNE, [p], CAL)
    assert missing == RetentionDecision(date(2032, 12, 31), "XA:CUSTOMS", True)


@pytest.mark.parametrize(
    ("event", "until"),
    [
        (StartEvent.ISSUE, date(2031, 6, 15)),
        (StartEvent.INVOICE_DATE, date(2031, 6, 15)),
        (StartEvent.END_OF_CALENDAR_YEAR, date(2031, 12, 31)),
        (StartEvent.END_OF_FISCAL_YEAR, date(2032, 3, 31)),
    ],
)
def test_exact_starts_from_the_record_itself(event: StartEvent, until: date) -> None:
    p = pack("XA", rule("R", 5, event))
    got = decide("CI", None, JUNE, [p], RecordDates(fiscal_year_start_month=4))
    assert got == RetentionDecision(until, "XA:R", False)


# ------------------------------------------------------------------------- real pack rows


def test_the_ticket_examples_on_the_de_rows() -> None:
    de = get_pack("DE")
    declaration = decide("CUSTOMS_DEC", TradeDirection.EXPORT, date(2026, 6, 15), [de], CAL)
    assert declaration == RetentionDecision(
        date(2036, 12, 31), "EU:BOOKS_AND_CUSTOMS_DOCUMENTS:DE", False
    )
    invoice = decide("CI", TradeDirection.EXPORT, date(2026, 6, 1), [de], CAL)
    assert invoice == RetentionDecision(date(2034, 12, 31), "EU:ACCOUNTING_VOUCHERS:DE", False)


def test_a_member_state_takes_its_own_longer_row_over_the_union_row() -> None:
    # The union-wide customs row is 3 years; DE's national row is 10.
    union_only = get_pack("EU").narrowed_to("BE")  # BE has no national row yet
    assert decide("CUSTOMS_DEC", None, JUNE, [union_only], CAL).retain_until == date(2029, 12, 31)
    assert decide("CUSTOMS_DEC", None, JUNE, [get_pack("DE")], CAL).retain_until == date(
        2036, 12, 31
    )


def test_india_keeps_invoices_eight_financial_years() -> None:
    india = get_pack("IN")
    fy_april = RecordDates(fiscal_year_start_month=4)
    got = decide("CI", TradeDirection.EXPORT, date(2026, 12, 6), [india], fy_april)
    # Companies Act 8 years from the FY close beats GST's 6 from the (assumed) annual return.
    assert got == RetentionDecision(date(2035, 3, 31), "IN:BOOKS_OF_ACCOUNT", False)


def test_korea_keeps_export_and_import_customs_documents_apart() -> None:
    kr = get_pack("KR")
    accepted = RecordDates(declaration_accepted_on=date(2026, 6, 20))
    export = candidates("CUSTOMS_DEC", TradeDirection.EXPORT, JUNE, [kr], accepted)
    imports = candidates("CUSTOMS_DEC", TradeDirection.IMPORT, JUNE, [kr], accepted)
    assert "KR:EXPORT_CUSTOMS_DOCUMENTS" in {d.basis for d in export}
    assert "KR:IMPORT_CUSTOMS_DOCUMENTS" not in {d.basis for d in export}
    assert "KR:IMPORT_CUSTOMS_DOCUMENTS" in {d.basis for d in imports}


# ------------------------------------------------------------------------- retained types


def test_retained_types_cover_trade_records_legacy_types_and_rule_types() -> None:
    legacy = RecordRetention(years=5, document_types=frozenset({"PACKING_LIST"}), basis="x")
    p = dataclasses.replace(
        pack("XA", rule("MSDS_TOO", 5, document_types=("MSDS",))), record_retention=legacy
    )
    types = retained_types([p])
    assert types >= TRADE_RECORD_TYPES
    assert {"PACKING_LIST", "MSDS"} <= types
    assert "MSDS" not in retained_types([GLOBAL])


def test_latest_orders_by_end_date_then_exactness_then_basis() -> None:
    a = RetentionDecision(date(2034, 12, 31), "XA:A", True)
    b = RetentionDecision(date(2034, 12, 31), "XB:B", False)
    c = RetentionDecision(date(2033, 1, 1), "XC:C", False)
    assert latest(a, b, c) == b
    assert latest(c) == c
    assert latest(a, RetentionDecision(date(2034, 12, 31), "XA:0", True)).basis == "XA:0"
