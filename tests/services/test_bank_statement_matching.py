"""Debit matching (#258, ADR 0374): which recorded payment out fits a statement debit, and the
debit lines the statement parsers now keep. Pure; synthetic data."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.bank_statement_constants import MatchReason
from app.services.bank_statement_matching import (
    AMOUNT_MISMATCH,
    CURRENCY_MISMATCH,
    LineFacts,
    PaymentFacts,
    amount_fit,
    fit,
    rank,
)
from app.services.bank_statement_service import mask_account
from app.services.payments.statements import parse_camt053, parse_csv, parse_mt940

D = Decimal
LINE = LineFacts(D("12040.00"), "USD", date(2026, 12, 2), ("SEA-77", "Freight SEA-77"))


def payment(**kw: object) -> PaymentFacts:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "amount": D("12000.00"),
        "currency": "USD",
        "payment_date": date(2026, 11, 30),
        "bank_charges": D("40.00"),
    }
    return PaymentFacts(**{**base, **kw})  # type: ignore[arg-type]


def test_ac2_amount_with_charges_is_suggested_with_its_reasons() -> None:
    found = fit(LINE, payment(bank_reference="SEA-77"))
    assert found is not None
    assert found.reasons == (
        MatchReason.AMOUNT_WITH_CHARGES,
        MatchReason.DATE_WITHIN_5_DAYS,
        MatchReason.BANK_REF_IN_REMITTANCE,
    )
    assert found.score == 0.91


def test_an_exact_amount_beats_one_that_needs_the_charges() -> None:
    exact = payment(amount=D("12040.00"), bank_charges=None)
    with_charges = payment()
    ranked = rank(LINE, [with_charges, exact])
    assert [p.id for p, _ in ranked] == [exact.id, with_charges.id]
    assert ranked[0][1].reasons[0] is MatchReason.AMOUNT_EXACT


def test_a_matching_bank_reference_ranks_a_payment_higher() -> None:
    plain = payment(payment_date=date(2026, 12, 2))
    referenced = payment(bank_reference="sea 77", payment_date=date(2026, 11, 28))
    ranked = rank(LINE, [plain, referenced])
    assert ranked[0][0].id == referenced.id


def test_a_short_bank_reference_proves_nothing() -> None:
    found = fit(LINE, payment(bank_reference="77"))
    assert found is not None
    assert MatchReason.BANK_REF_IN_REMITTANCE not in found.reasons


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("12000.00", MatchReason.AMOUNT_EXACT),
        ("12040.00", MatchReason.AMOUNT_WITH_CHARGES),
        ("11960.00", MatchReason.AMOUNT_WITH_CHARGES),
        ("12040.01", AMOUNT_MISMATCH),
        ("11959.99", AMOUNT_MISMATCH),
    ],
)
def test_amount_must_agree_within_the_charges(amount: str, expected: object) -> None:
    line = LineFacts(D(amount), "USD", date(2026, 12, 2))
    assert amount_fit(line, payment()) == expected


def test_no_charges_means_the_amount_must_be_equal() -> None:
    assert amount_fit(LINE, payment(bank_charges=None)) == AMOUNT_MISMATCH
    assert amount_fit(LINE, payment(amount=D("12040.00"), bank_charges=None)) is (
        MatchReason.AMOUNT_EXACT
    )


def test_ac3_a_different_currency_needs_a_converted_amount_that_matches() -> None:
    eur = payment(currency="EUR", amount=D("11000.00"))
    assert amount_fit(LINE, eur) == CURRENCY_MISMATCH
    converted = payment(
        currency="EUR",
        amount=D("11000.00"),
        converted_amount=D("12040.00"),
        converted_currency="USD",
    )
    assert amount_fit(LINE, converted) is MatchReason.AMOUNT_CONVERTED
    off = payment(
        currency="EUR",
        amount=D("11000.00"),
        converted_amount=D("12000.00"),
        converted_currency="USD",
    )
    assert amount_fit(LINE, off) == AMOUNT_MISMATCH


@pytest.mark.parametrize(
    ("paid_on", "suggested"),
    [
        (date(2026, 11, 27), True),  # five days before
        (date(2026, 11, 26), False),
        (date(2026, 12, 7), True),  # five days after
        (date(2026, 12, 8), False),
    ],
)
def test_suggestions_stay_within_five_days(paid_on: date, suggested: bool) -> None:
    assert (fit(LINE, payment(payment_date=paid_on)) is not None) is suggested


def test_at_most_ten_suggestions_nearest_first() -> None:
    many = [payment(payment_date=date(2026, 12, 2 + (i % 3))) for i in range(14)]
    ranked = rank(LINE, many)
    assert len(ranked) == 10
    assert ranked[0][0].payment_date == date(2026, 12, 2)


def test_account_is_masked_to_its_last_four() -> None:
    assert mask_account("DE89 3704 0044 0532 0130 00") == "****3000"
    assert mask_account("SYNTH0001/1") == "****0011"
    assert mask_account(None) is None


# ---------------------------------------------------------------- the parsers keep debits

MT940 = """\
:20:STMT-258
:25:123456789012
:28C:1/1
:60F:C261130USD1000,00
:61:2612011201C500,00NTRFNONREF//CR-1
:86:/ORDP//NAME/BUYER ONE SYNTHETIC/REMI/PAYMENT ONE
:61:2612021202D12040,00NTRFNONREF//SEA-77
:86:/BENM//NAME/Seaways Forwarding/REMI/Freight SEA-77
:61:261203D25,00NCHGNONREF//CHG-1
:86:Charges
:62F:C261203USD1000,00
-"""


def test_mt940_keeps_its_debits_beside_the_credits() -> None:
    parsed = parse_mt940(MT940)
    assert [ln.amount for ln in parsed.lines] == [D("500.00")]
    assert parsed.skipped_debits == 2
    freight, charges = parsed.debits
    assert (freight.amount, freight.currency, freight.value_date) == (
        D("12040.00"),
        "USD",
        date(2026, 12, 2),
    )
    assert freight.bank_reference == "SEA-77"
    assert freight.payer_name == "Seaways Forwarding"
    assert freight.booking_date == date(2026, 12, 2)
    assert charges.booking_date is None
    assert (parsed.opening_balance, parsed.closing_balance) == (D("1000.00"), D("1000.00"))


def test_mt940_debit_balances_are_negative() -> None:
    parsed = parse_mt940(MT940.replace(":60F:C", ":60F:D"))
    assert parsed.opening_balance == D("-1000.00")


def test_csv_keeps_its_debits() -> None:
    parsed = parse_csv(
        "Date,Reference,Amount,Currency,Description\n"
        "2026-12-01,R1,100.00,USD,Credit\n"
        "2026-12-02,R2,-40.00,USD,Fee\n"
        "2026-12-03,R3,0,USD,Nothing\n",
    )
    assert [ln.amount for ln in parsed.lines] == [D("100.00")]
    assert [(ln.amount, ln.bank_reference) for ln in parsed.debits] == [(D("40.00"), "R2")]
    assert parsed.skipped_debits == 2


CAMT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
<Acct><Id><IBAN>DE89370400440532013000</IBAN></Id><Ccy>EUR</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt>
<CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">655.00</Amt>
<CdtDbtInd>DBIT</CdtDbtInd></Bal>
<Ntry><Amt Ccy="EUR">345.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts>
<BookgDt><Dt>2026-12-02</Dt></BookgDt><ValDt><Dt>2026-12-03</Dt></ValDt>
<AcctSvcrRef>SYN-D-1</AcctSvcrRef></Ntry>
</Stmt></BkToCstmrStmt></Document>"""


def test_camt_keeps_its_debits_balances_and_booking_dates() -> None:
    parsed = parse_camt053(CAMT.encode())
    assert parsed.lines == ()
    (debit,) = parsed.debits
    assert (debit.amount, debit.currency, debit.bank_reference) == (D("345.00"), "EUR", "SYN-D-1")
    assert (debit.booking_date, debit.value_date) == (date(2026, 12, 2), date(2026, 12, 3))
    assert parsed.opening_balance == D("1000.00")
    assert parsed.closing_balance == D("-655.00")


# ---------------------------------------------------------------- reversals, balances, issues


def _mt940(
    *lines: str, opening: str = "C261130USD1000,00", closing: str = "C261203USD1000,00"
) -> str:
    body = "\n".join(lines)
    return f":20:X\n:25:123456789012\n:60F:{opening}\n{body}\n:62F:{closing}\n-"


def test_mt940_reversals_follow_their_marks() -> None:
    parsed = parse_mt940(
        _mt940(
            ":61:261201RC50,00NTRFNONREF//RV-C\n:86:Reversal of a credit",
            ":61:261202RD70,00NTRFNONREF//RV-D\n:86:Reversal of a debit",
            closing="C261203USD1020,00",
        )
    )
    assert [ln.bank_reference for ln in parsed.debits] == ["RV-C"]
    assert [ln.bank_reference for ln in parsed.lines] == ["RV-D"]
    assert parsed.issues == ()


def test_mt940_balances_that_add_up_raise_no_issue_and_a_zero_closing_counts() -> None:
    parsed = parse_mt940(
        _mt940(":61:261201D1000,00NTRFNONREF//D1\n:86:Out", closing="C261203USD0,00")
    )
    assert parsed.closing_balance == D("0.00")
    assert parsed.issues == ()


def test_mt940_balance_mismatch_is_an_issue() -> None:
    parsed = parse_mt940(_mt940(":61:261201D10,00NTRFNONREF//D1\n:86:Out"))
    assert [i.code for i in parsed.issues] == ["balance_mismatch"]


def test_mt940_debit_before_the_currency_is_known_is_reported() -> None:
    parsed = parse_mt940(":20:X\n:25:1\n:61:261201D10,00NTRFNONREF//D1\n:86:Out\n-")
    assert parsed.debits == ()
    assert parsed.skipped_debits == 1
    assert [i.code for i in parsed.issues] == ["no_currency"]


def test_csv_debit_with_a_bad_currency_is_reported_and_keeps_its_reference() -> None:
    parsed = parse_csv(
        "Date,Reference,Amount,Currency\n2026-12-02,R2,-40.00,XX\n2026-12-03,R3,-5.00,USD\n"
    )
    assert [i.code for i in parsed.issues] == ["bad_currency"]
    assert [(d.bank_reference, d.amount) for d in parsed.debits] == [("R3", D("5.00"))]


def _camt(closing: str, entry_indicator: str = "DBIT", amount: str = "345.00") -> bytes:
    return (
        CAMT.replace(
            '<Amt Ccy="EUR">655.00</Amt>\n<CdtDbtInd>DBIT</CdtDbtInd></Bal>',
            f'<Amt Ccy="EUR">{closing}</Amt>\n<CdtDbtInd>CRDT</CdtDbtInd></Bal>',
        )
        .replace('<Amt Ccy="EUR">345.00</Amt>', f'<Amt Ccy="EUR">{amount}</Amt>')
        .encode()
    )


def test_camt_debit_balances_add_up_and_a_zero_closing_is_not_missing() -> None:
    parsed = parse_camt053(_camt("655.00"))
    assert parsed.closing_balance == D("655.00")
    assert parsed.issues == ()
    zero = parse_camt053(_camt("0.00", amount="1000.00"))
    assert zero.closing_balance == D("0.00")
    assert zero.issues == ()


def test_camt_balance_mismatch_is_an_issue() -> None:
    parsed = parse_camt053(_camt("999.00"))
    assert [i.code for i in parsed.issues] == ["balance_mismatch"]


def test_camt_debit_with_a_bad_amount_keeps_its_issue() -> None:
    parsed = parse_camt053(CAMT.replace("345.00", "abc").encode())
    assert parsed.debits == ()
    assert "bad_amount" in [i.code for i in parsed.issues]
