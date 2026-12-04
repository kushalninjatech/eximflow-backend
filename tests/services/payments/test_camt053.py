"""CAMT.053 (ISO 20022) statement parsing, synthetic fixtures only."""

from __future__ import annotations

import codecs
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.services.payments.statements import (
    StatementError,
    StatementFormat,
    detect_format,
    parse_camt053,
    parse_statement,
)

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "statements"


def fixture(name: str) -> bytes:
    return (FIX / name).read_bytes()


def wrap(entries: str, *, ns: str = "camt.053.001.02", acct: str | None = None) -> bytes:
    acct = acct if acct is not None else "<Acct><Id><IBAN>DE00SYN1</IBAN></Id><Ccy>EUR</Ccy></Acct>"
    return (
        f'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:{ns}"><BkToCstmrStmt><Stmt>{acct}'
        f"{entries}</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def entry(
    amt: str = "10.00",
    *,
    ind: str = "CRDT",
    sts: str = "<Sts>BOOK</Sts>",
    extra: str = "",
    dates: str = "<ValDt><Dt>2026-12-01</Dt></ValDt>",
    ccy: str = "EUR",
    details: str = "",
) -> str:
    return (
        f'<Ntry><Amt Ccy="{ccy}">{amt}</Amt><CdtDbtInd>{ind}</CdtDbtInd>{extra}{sts}{dates}'
        f"{details}</Ntry>"
    )


def test_ac1_v02_three_credits_two_debits() -> None:
    parsed = parse_statement(fixture("camt053_v02.xml"))
    assert parsed.format is StatementFormat.CAMT053
    assert parsed.account == "DE00SYNTHETIC0000000001"
    assert len(parsed.lines) == 3
    assert parsed.skipped_debits == 2
    first = parsed.lines[0]
    assert first.amount == Decimal("12500.00")
    assert first.currency == "EUR"
    assert first.value_date == date(2026, 12, 1)
    assert first.payer_name == "Nordhafen Handel GmbH"
    assert first.customer_reference == "INV-26-0042"
    assert first.bank_reference == "SYN-REF-1"
    assert first.description == "Invoice INV-26-0042"
    assert parsed.issues == ()


def test_ac2_v08_identical_to_v02() -> None:
    v02 = parse_statement(fixture("camt053_v02.xml"))
    v08 = parse_statement(fixture("camt053_v08.xml"))
    assert v08.lines == v02.lines
    assert v08.skipped_debits == v02.skipped_debits
    assert v08.account == v02.account


def test_notprovided_end_to_end_id_is_not_a_reference() -> None:
    parsed = parse_camt053(fixture("camt053_v02.xml"))
    assert parsed.lines[2].customer_reference is None


def test_ac3_batched_entry_one_line_per_transaction() -> None:
    parsed = parse_camt053(fixture("camt053_batched.xml"))
    a, b = parsed.lines
    assert (a.amount, a.payer_name, a.customer_reference) == (
        Decimal("1000.00"),
        "Alpha Trading Synthetic Ltd",
        "INV-26-0050",
    )
    assert (b.amount, b.payer_name, b.customer_reference) == (
        Decimal("2000.00"),
        "Beta Imports Synthetic Ltd",
        "INV-26-0051",
    )
    assert b.description == "RF-INV-26-0051"
    assert a.bank_reference != b.bank_reference
    assert {a.bank_reference, b.bank_reference} == {"SYN-BATCH-1/1", "SYN-BATCH-1/2"}


def test_batched_amounts_in_amtdtls() -> None:
    tx = (
        '<NtryDtls><TxDtls><AmtDtls><TxAmt><Amt Ccy="EUR">4.00</Amt></TxAmt></AmtDtls></TxDtls>'
        '<TxDtls><AmtDtls><TxAmt><Amt Ccy="EUR">6.00</Amt></TxAmt></AmtDtls></TxDtls></NtryDtls>'
    )
    parsed = parse_camt053(wrap(entry("10.00", details=tx)))
    assert [ln.amount for ln in parsed.lines] == [Decimal("4.00"), Decimal("6.00")]


def test_batched_without_own_amounts_is_one_line() -> None:
    tx = (
        "<NtryDtls><TxDtls><RmtInf><Ustrd>one</Ustrd></RmtInf></TxDtls>"
        "<TxDtls><RmtInf><Ustrd>two</Ustrd></RmtInf></TxDtls></NtryDtls>"
    )
    (line,) = parse_camt053(wrap(entry("10.00", details=tx))).lines
    assert line.amount == Decimal("10.00")
    assert line.description == "one two"
    assert line.payer_name is None


def test_ac4_reversal_and_not_booked_skipped_with_issues() -> None:
    xml = wrap(
        entry("1.00", extra="<RvslInd>true</RvslInd>")
        + entry("2.00", sts="<Sts>PDNG</Sts>")
        + entry("3.00", sts="<Sts><Cd>INFO</Cd></Sts>")
        + entry("4.00", sts="")
        + entry("5.00")
    )
    parsed = parse_camt053(xml)
    assert [ln.amount for ln in parsed.lines] == [Decimal("5.00")]
    assert [(i.line_no, i.code) for i in parsed.issues] == [
        (1, "reversal_skipped"),
        (2, "not_booked"),
        (3, "not_booked"),
        (4, "not_booked"),
    ]
    assert parsed.skipped_debits == 0


def test_stmt_status_code_form() -> None:
    parsed = parse_camt053(wrap(entry("2.00", sts="<Sts><Cd>BOOK</Cd></Sts>")))
    assert len(parsed.lines) == 1


def test_several_statements_all_imported() -> None:
    body = "<Acct><Id><Othr><Id>ACC-{n}</Id></Othr></Id><Ccy>USD</Ccy></Acct>{e}"
    stmts = "".join(
        f"<Stmt>{body.format(n=n, e=entry(a, ccy='USD'))}</Stmt>"
        for n, a in ((1, "1.00"), (2, "2.00"))
    )
    xml = (
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.04"><BkToCstmrStmt>'
        f"{stmts}</BkToCstmrStmt></Document>"
    ).encode()
    parsed = parse_camt053(xml)
    assert [ln.amount for ln in parsed.lines] == [Decimal("1.00"), Decimal("2.00")]
    assert parsed.account == "ACC-1, ACC-2"


def test_currency_from_balance_when_account_has_none() -> None:
    acct = '<Acct><Id><IBAN>X</IBAN></Id></Acct><Bal><Amt Ccy="GBP">5.00</Amt></Bal>'
    xml = wrap(
        "<Ntry><Amt>7.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>"
        "<ValDt><Dt>2026-12-01</Dt></ValDt></Ntry>",
        acct=acct,
    )
    (line,) = parse_camt053(xml).lines
    assert line.currency == "GBP"


def test_missing_currency_everywhere_is_bad_currency() -> None:
    xml = wrap(
        "<Ntry><Amt>7.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>"
        "<ValDt><Dt>2026-12-01</Dt></ValDt></Ntry>",
        acct="<Acct><Id><IBAN>X</IBAN></Id></Acct>",
    )
    parsed = parse_camt053(xml)
    assert parsed.lines == ()
    assert [i.code for i in parsed.issues] == ["bad_currency"]


@pytest.mark.parametrize("amt", ["10.005", "abc", "1e3", "-5.00", "0.00", ""])
def test_bad_amounts_are_line_issues(amt: str) -> None:
    parsed = parse_camt053(wrap(entry(amt) + entry("1.00")))
    assert [ln.amount for ln in parsed.lines] == [Decimal("1.00")]
    assert [i.code for i in parsed.issues] == ["bad_amount"]


def test_minor_units_of_the_currency() -> None:
    jpy = parse_camt053(wrap(entry("100.50", ccy="JPY") + entry("100", ccy="JPY")))
    assert [ln.amount for ln in jpy.lines] == [Decimal("100")]
    assert [i.code for i in jpy.issues] == ["bad_amount"]


def test_value_date_falls_back_to_booking_date_and_datetime() -> None:
    parsed = parse_camt053(
        wrap(
            entry("1.00", dates="<BookgDt><DtTm>2026-12-03T10:15:00+01:00</DtTm></BookgDt>")
            + entry("2.00", dates="<ValDt><DtTm>2026-12-04T23:59:59</DtTm></ValDt>")
            + entry("3.00", dates="")
        )
    )
    assert [ln.value_date for ln in parsed.lines] == [date(2026, 12, 3), date(2026, 12, 4)]
    assert [i.code for i in parsed.issues] == ["bad_date"]


def test_missing_direction_is_bad_line() -> None:
    parsed = parse_camt053(wrap(entry("1.00", ind="")))
    assert [i.code for i in parsed.issues] == ["bad_line"]


def test_structured_ref_and_additional_info() -> None:
    tx = (
        "<NtryDtls><TxDtls><RmtInf><Strd><CdtrRefInf><Ref>RF99</Ref></CdtrRefInf></Strd></RmtInf>"
        "<AddtlTxInf>extra words</AddtlTxInf></TxDtls></NtryDtls>"
    )
    (line,) = parse_camt053(wrap(entry(details=tx))).lines
    assert line.customer_reference == "RF99"
    assert line.description == "RF99 extra words"


def test_transaction_level_bank_reference_wins() -> None:
    tx = "<NtryDtls><TxDtls><Refs><AcctSvcrRef>TX-REF</AcctSvcrRef></Refs></TxDtls></NtryDtls>"
    (line,) = parse_camt053(wrap(entry(extra="<AcctSvcrRef>E-REF</AcctSvcrRef>", details=tx))).lines
    assert line.bank_reference == "TX-REF"


@pytest.mark.parametrize("path", ["camt052.xml"])
def test_ac6_other_messages_unsupported(path: str) -> None:
    with pytest.raises(StatementError) as err:
        parse_statement(fixture(path))
    assert err.value.code == "statement_unsupported"
    assert "camt.052.001.02" in err.value.detail


@pytest.mark.parametrize(
    "xml",
    [
        b"<Document xmlns='urn:iso:std:iso:20022:tech:xsd:camt.054.001.02'/>",
        b"<Document xmlns='urn:iso:std:iso:20022:tech:xsd:camt.053.001.01'/>",
        b"<Document xmlns='urn:iso:std:iso:20022:tech:xsd:camt.053.001.14'/>",
        b"<Document xmlns='urn:iso:std:iso:20022:tech:xsd:pain.001.001.03'/>",
        b"<Document/>",
        b"<html><body/></html>",
    ],
)
def test_unsupported_variants(xml: bytes) -> None:
    with pytest.raises(StatementError) as err:
        parse_statement(xml)
    assert err.value.code == "statement_unsupported"


@pytest.mark.parametrize("version", range(2, 14))
def test_all_supported_versions(version: int) -> None:
    parsed = parse_camt053(wrap(entry(), ns=f"camt.053.001.{version:02d}"))
    assert len(parsed.lines) == 1


def test_no_stmt_is_invalid() -> None:
    xml = b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt/></Document>'
    with pytest.raises(StatementError) as err:
        parse_camt053(xml)
    assert err.value.code == "statement_invalid"


def test_malformed_xml_is_invalid() -> None:
    with pytest.raises(StatementError) as err:
        parse_statement(b"<Document><oops></Document>")
    assert err.value.code == "statement_invalid"


def test_entity_declaration_is_refused_and_not_expanded() -> None:
    xml = (
        b'<?xml version="1.0"?><!DOCTYPE Document [<!ENTITY boom "BOOM">]>'
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>'
        b"<Acct><Id><IBAN>&boom;</IBAN></Id></Acct></Stmt></BkToCstmrStmt></Document>"
    )
    with pytest.raises(StatementError) as err:
        parse_statement(xml)
    assert err.value.code == "statement_invalid"
    assert "BOOM" not in err.value.detail


def test_billion_laughs_refused() -> None:
    xml = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">'
        b'<!ENTITY c "&b;&b;&b;&b;">]><Document>&c;</Document>'
    )
    with pytest.raises(StatementError) as err:
        parse_camt053(xml)
    assert err.value.code == "statement_invalid"


def test_external_entity_refused() -> None:
    xml = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b"<Document>&x;</Document>"
    )
    with pytest.raises(StatementError) as err:
        parse_camt053(xml)
    assert err.value.code == "statement_invalid"


def test_detect_format_xml_and_bom() -> None:
    assert detect_format('<?xml version="1.0"?><Document/>') is StatementFormat.CAMT053
    parsed = parse_statement(b"\xef\xbb\xbf" + fixture("camt053_v02.xml"))
    assert len(parsed.lines) == 3


def _amt_tx(amount: str, ccy: str = "EUR", ind: str = "") -> str:
    return (
        f'<TxDtls>{ind}<AmtDtls><TxAmt><Amt Ccy="{ccy}">{amount}</Amt></TxAmt></AmtDtls></TxDtls>'
    )


def test_split_parts_in_another_currency_stay_one_line() -> None:
    tx = f"<NtryDtls>{_amt_tx('60.00', 'USD')}{_amt_tx('55.00', 'USD')}</NtryDtls>"
    (line,) = parse_camt053(wrap(entry("100.00", details=tx))).lines
    assert (line.amount, line.currency) == (Decimal("100.00"), "EUR")


def test_split_parts_not_summing_to_the_entry_stay_one_line() -> None:
    tx = f"<NtryDtls>{_amt_tx('60.00')}{_amt_tx('55.00')}</NtryDtls>"
    (line,) = parse_camt053(wrap(entry("100.00", details=tx))).lines
    assert line.amount == Decimal("100.00")


def test_split_with_a_debit_part_stays_one_line() -> None:
    tx = (
        "<NtryDtls>"
        f"{_amt_tx('10.00', ind='<CdtDbtInd>CRDT</CdtDbtInd>')}"
        f"{_amt_tx('5.00', ind='<CdtDbtInd>DBIT</CdtDbtInd>')}"
        "</NtryDtls>"
    )
    (line,) = parse_camt053(wrap(entry("5.00", details=tx))).lines
    assert line.amount == Decimal("5.00")


def test_several_ntrydtls_blocks_are_all_read() -> None:
    tx = f"<NtryDtls>{_amt_tx('10.00')}</NtryDtls><NtryDtls>{_amt_tx('20.00')}</NtryDtls>"
    parsed = parse_camt053(wrap(entry("30.00", details=tx)))
    assert [ln.amount for ln in parsed.lines] == [Decimal("10.00"), Decimal("20.00")]


def test_utf16_xml_is_read_as_camt() -> None:
    raw = wrap(entry("10.00")).decode()
    parsed = parse_statement(codecs.BOM_UTF16_LE + raw.encode("utf-16-le"))
    assert [ln.amount for ln in parsed.lines] == [Decimal("10.00")]
