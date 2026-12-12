"""Statement column rules applied to bank CSV files (#266): pure, no database."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.exceptions import UnprocessableError
from app.schemas.statement_rule import StatementCsvRule
from app.services.payments.csv_rules import (
    RuleColumnsError,
    parse_amount_as,
    parse_date_as,
    saved_rule,
    validate_rule,
)
from app.services.payments.statements import parse_csv, parse_statement

GERMAN = StatementCsvRule(
    date_column="Buchungstag",
    date_format="DD.MM.YYYY",
    credit_column="Haben",
    debit_column="Soll",
    counterparty_column="Auftraggeber",
    reference_columns=["Verwendungszweck"],
    decimal_separator=",",
)
FILE = (
    "Buchungstag;Auftraggeber;Verwendungszweck;Soll;Haben\n"
    "01.12.2026;Nordhafen Handel;Invoice INV-26-0042;;12.500,00\n"
    "02.12.2026;Seaways;Freight SEA-77;1.200,50;\n"
    "\n"
    "03.12.2026;;;;\n"
    "xx.12.2026;Broken;Bad date;;5,00\n"
    "04.12.2026;Broken;Bad amount;;12.5,0,0\n"
)


def test_ac1_german_debit_credit_columns_decimal_commas() -> None:
    parsed = parse_csv(FILE, default_currency="EUR", rule=GERMAN)
    (credit,) = parsed.lines
    assert credit.amount == Decimal("12500.00")
    assert isinstance(credit.amount, Decimal)
    assert (credit.value_date, credit.currency) == (date(2026, 12, 1), "EUR")
    assert credit.payer_name == "Nordhafen Handel"
    assert credit.description == "Invoice INV-26-0042"
    (debit,) = parsed.debits
    assert debit.amount == Decimal("1200.50")
    assert debit.value_date == date(2026, 12, 2)
    assert parsed.skipped_debits == 1
    assert {(i.line_no, i.code) for i in parsed.issues} == {
        (5, "bad_amount"),
        (6, "bad_date"),
        (7, "bad_amount"),
    }


def test_rule_goes_through_parse_statement_for_csv() -> None:
    parsed = parse_statement(FILE.encode(), default_currency="EUR", rule=GERMAN)
    assert [ln.amount for ln in parsed.lines] == [Decimal("12500.00")]


def test_ac5_without_a_rule_the_header_is_guessed_as_before() -> None:
    text = "Date,Amount,Currency\n2026-12-01,10.50,USD\n"
    parsed = parse_csv(text)
    assert [ln.amount for ln in parsed.lines] == [Decimal("10.50")]
    assert parse_csv(text, rule=None) == parsed


def test_single_signed_amount_column_and_sign() -> None:
    text = "Datum,Betrag,Waehrung\n2026-12-01,100.00,USD\n2026-12-02,-40.00,USD\n"
    rule = StatementCsvRule(
        date_column="datum",  # header match ignores case
        date_format="YYYY-MM-DD",
        amount_column="Betrag",
        currency_column="Waehrung",
    )
    parsed = parse_csv(text, rule=rule)
    assert [ln.amount for ln in parsed.lines] == [Decimal("100.00")]
    assert [ln.amount for ln in parsed.debits] == [Decimal("40.00")]
    flipped = rule.model_copy(update={"sign": "debit_positive"})
    parsed = parse_csv(text, rule=flipped)
    assert [ln.amount for ln in parsed.lines] == [Decimal("40.00")]
    assert [ln.amount for ln in parsed.debits] == [Decimal("100.00")]


def test_skip_rows_preamble_and_account_label() -> None:
    text = "Account,12345678\nExported 2026-12-05\nDate,Amt\n01/12/2026,5.00\n"
    rule = StatementCsvRule(
        date_column="Date", date_format="DD/MM/YYYY", amount_column="Amt", skip_rows=2
    )
    parsed = parse_csv(text, default_currency="USD", rule=rule)
    assert parsed.account == "12345678"
    assert parsed.lines[0].line_no == 4


def test_ac3_missing_columns_are_listed() -> None:
    rule = GERMAN.model_copy(
        update={"counterparty_column": "Zahler", "debit_column": "Lastschrift"}
    )
    with pytest.raises(RuleColumnsError) as err:
        parse_csv(FILE, default_currency="EUR", rule=rule)
    assert err.value.missing == ["Lastschrift", "Zahler"]
    assert err.value.code == "statement_rule_columns"


def test_no_currency_without_a_default_is_an_issue() -> None:
    parsed = parse_csv(FILE, rule=GERMAN)
    assert not parsed.lines
    assert [i.code for i in parsed.issues] == ["no_currency"]


def test_skipping_past_the_end_is_refused() -> None:
    rule = GERMAN.model_copy(update={"skip_rows": 50})
    with pytest.raises(Exception, match="no header row"):
        parse_csv(FILE, default_currency="EUR", rule=rule)


@pytest.mark.parametrize(
    "update",
    [
        {"amount_column": "Betrag"},  # both an amount and the pair
        {"credit_column": None, "debit_column": None},  # neither
        {"debit_column": None},  # half a pair
        {"debit_column": "haben"},  # the same column twice
    ],
)
def test_ac2_bad_combinations_are_statement_rule_invalid(update: dict[str, str | None]) -> None:
    rule = GERMAN.model_copy(update=update)
    with pytest.raises(UnprocessableError) as err:
        validate_rule(rule)
    assert err.value.details["code"] == "statement_rule_invalid"
    with pytest.raises(UnprocessableError):
        parse_csv(FILE, default_currency="EUR", rule=rule)


def test_schema_refuses_unknown_formats_and_fields() -> None:
    body = GERMAN.model_dump()
    with pytest.raises(ValidationError):
        StatementCsvRule.model_validate({**body, "date_format": "YY-DD-MM"})
    with pytest.raises(ValidationError):
        StatementCsvRule.model_validate({**body, "decimal_separator": ";"})
    with pytest.raises(ValidationError):
        StatementCsvRule.model_validate({**body, "surprise": 1})


@pytest.mark.parametrize(
    ("raw", "sep", "expected"),
    [
        ("12.500,00", ",", "12500.00"),
        ("1234,5", ",", "1234.5"),
        ("12,500.00", ".", "12500.00"),
        ("(99.10)", ".", "-99.10"),
        ("-5,00", ",", "-5.00"),
        ("5,00-", ",", "-5.00"),
        ("EUR 10,00", ",", "10.00"),
        ("12.500,00", ".", None),  # decimal commas under a "." rule: never guessed
        ("12,500.00", ",", None),
        ("10.00 DR", ".", "-10.00"),
        ("10.00 Dr", ".", "-10.00"),
        ("10,00 CR", ",", "10.00"),
        ("1x2.00", ".", None),  # letters inside a number are refused, not dropped
        ("abc", ".", None),
        ("", ".", None),
    ],
)
def test_amounts_follow_the_rules_separator(raw: str, sep: str, expected: str | None) -> None:
    got = parse_amount_as(raw, sep)
    assert got == (Decimal(expected) if expected is not None else None)


def test_dates_follow_the_rules_format() -> None:
    assert parse_date_as("01.12.2026", "DD.MM.YYYY") == date(2026, 12, 1)
    assert parse_date_as("12/01/2026", "MM/DD/YYYY") == date(2026, 12, 1)
    assert parse_date_as("01/12/2026", "DD/MM/YYYY") == date(2026, 12, 1)
    assert parse_date_as("2026-12-01 10:00:00", "YYYY-MM-DD") == date(2026, 12, 1)
    assert parse_date_as("2026-12-01", "DD.MM.YYYY") is None
    assert parse_date_as("31.02.2026", "DD.MM.YYYY") is None


def test_saved_rule_reads_the_stored_json() -> None:
    class Row:
        statement_csv_rule: dict[str, object] | None = None

    row = Row()
    assert saved_rule(row) is None
    row.statement_csv_rule = GERMAN.model_dump(mode="json")
    assert saved_rule(row) == GERMAN
    row.statement_csv_rule = {"date_column": 3}  # an older shape that no longer reads
    assert saved_rule(row) is None


def test_both_credit_and_debit_is_a_row_issue() -> None:
    text = "Buchungstag;Soll;Haben\n01.12.2026;5,00;7,00\n02.12.2026;0,00;7,00\n"
    rule = StatementCsvRule(
        date_column="Buchungstag",
        date_format="DD.MM.YYYY",
        credit_column="Haben",
        debit_column="Soll",
        decimal_separator=",",
    )
    parsed = parse_csv(text, default_currency="EUR", rule=rule)
    assert [(i.line_no, i.code) for i in parsed.issues] == [(2, "ambiguous_amount")]
    assert [ln.amount for ln in parsed.lines] == [Decimal("7.00")]


def test_a_dr_suffixed_amount_is_a_debit_not_a_receipt() -> None:
    text = "Date,Amt\n01/12/2026,10.00 DR\n02/12/2026,20.00 CR\n"
    rule = StatementCsvRule(date_column="Date", date_format="DD/MM/YYYY", amount_column="Amt")
    parsed = parse_csv(text, default_currency="USD", rule=rule)
    assert [ln.amount for ln in parsed.lines] == [Decimal("20.00")]
    assert [ln.amount for ln in parsed.debits] == [Decimal("10.00")]


def test_a_preamble_of_another_width_does_not_confuse_the_delimiter() -> None:
    text = "Account;123456789012\n" + FILE
    rule = GERMAN.model_copy(update={"skip_rows": 1})
    parsed = parse_csv(text, default_currency="EUR", rule=rule)
    assert parsed.account == "123456789012"
    assert [ln.amount for ln in parsed.lines] == [Decimal("12500.00")]
    from app.services.payments.csv_rules import csv_account_hint

    assert csv_account_hint(text.encode()) == "123456789012"
    assert csv_account_hint(b"Date,Amount\n2026-12-01,5\n") is None
