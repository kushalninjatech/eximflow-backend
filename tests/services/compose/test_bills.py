"""Bills of exchange and bank covering letters (ADR 0095): amounts in words, tenor, drawee,
payee and the documents enclosed, from master data only."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.services.compose.context import BankSnap
from app.services.compose.formatting import amount_in_words, integer_in_words
from app.services.compose.loader import bill_snapshot, enclosure_list
from app.services.compose.sample import sample_master


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (0, "ZERO"),
        (7, "SEVEN"),
        (19, "NINETEEN"),
        (20, "TWENTY"),
        (45, "FORTY-FIVE"),
        (100, "ONE HUNDRED"),
        (1005, "ONE THOUSAND FIVE"),
        (12345, "TWELVE THOUSAND THREE HUNDRED FORTY-FIVE"),
        (1_000_000, "ONE MILLION"),
        (2_000_000_001, "TWO BILLION ONE"),
    ],
)
def test_integer_in_words(n: int, words: str) -> None:
    assert integer_in_words(n) == words


def test_negative_amounts_have_no_words() -> None:
    with pytest.raises(ValueError, match="negative"):
        integer_in_words(-1)


@pytest.mark.parametrize(
    ("amount", "currency", "words"),
    [
        ("20000.00", "USD", "USD TWENTY THOUSAND AND 00/100 ONLY"),
        ("115.5", "EUR", "EUR ONE HUNDRED FIFTEEN AND 50/100 ONLY"),
        ("1005", "JPY", "JPY ONE THOUSAND FIVE ONLY"),
        ("1.2345", "KWD", "KWD ONE AND 235/1000 ONLY"),
        ("0.005", "USD", "USD ZERO AND 01/100 ONLY"),
    ],
)
def test_amount_in_words_rounds_like_printed_amounts(
    amount: str, currency: str, words: str
) -> None:
    assert amount_in_words(Decimal(amount), currency) == words


def test_under_an_lc_the_bill_is_drawn_on_the_lc_drawee() -> None:
    master = sample_master()
    assert master.lc is not None
    lc = master.lc.model_copy(
        update={"draft_terms": "at 90 days after BL date", "drawee": "ISSUING BANK\nHAMBURG"}
    )
    bill = bill_snapshot(master.model_copy(update={"lc": lc}), "INV-1")
    assert bill.tenor == "AT 90 DAYS AFTER BL DATE"
    assert bill.drawee_lines == ["ISSUING BANK", "HAMBURG"]
    assert bill.drawn_under is not None
    assert bill.drawn_under.startswith("DRAWN UNDER DOCUMENTARY CREDIT NO. SYNLC0001")
    assert bill.collection_terms == "LC"
    assert bill.payee == "OURSELVES"


def test_without_an_lc_the_buyer_is_the_drawee_and_our_bank_the_payee() -> None:
    master = sample_master(with_lc=False).model_copy(
        update={
            "payment_method": "dp",
            "bank": BankSnap(currency="USD", account_holder="Us", bank_name="Synthetic Bank"),
        }
    )
    bill = bill_snapshot(master, "INV-9")
    assert bill.tenor == "AT SIGHT"
    assert bill.drawee_lines == master.buyer.block()
    assert bill.payee == "THE ORDER OF SYNTHETIC BANK"
    assert bill.drawn_under == "AGAINST INVOICE NO. INV-9"
    assert bill.collection_terms == "D/P"
    assert any("URC 522" in i for i in bill.instructions)


def test_a_usance_collection_prints_the_payment_terms_as_tenor() -> None:
    master = sample_master(with_lc=False).model_copy(
        update={"payment_method": "da", "payment_terms": "D/A 60 days from BL date"}
    )
    bill = bill_snapshot(master, None)
    assert bill.tenor == "D/A 60 DAYS FROM BL DATE"
    assert bill.drawn_under is None
    assert bill.collection_terms == "D/A"


@dataclass
class _Doc:
    document_type_code: str
    doc_number: str | None = None


def test_enclosures_follow_the_bank_order_and_skip_what_isnt_sent() -> None:
    docs = [
        _Doc("PL", "PL-1"),
        _Doc("OTHER"),
        _Doc("BANK_COVER", "BCL-1"),
        _Doc("CI", "INV-1"),
        _Doc("BL", "BL-1"),
        _Doc("DRAFT", "BOE-1"),
        _Doc("HEALTH", "H-1"),
    ]
    out = enclosure_list(docs)
    assert [e.type_code for e in out] == ["DRAFT", "CI", "PL", "BL", "HEALTH"]
    assert (out[0].originals, out[0].copies) == (2, 0)
    assert (out[3].originals, out[3].copies) == (3, 3)
    assert out[1].name == "Commercial invoice"
