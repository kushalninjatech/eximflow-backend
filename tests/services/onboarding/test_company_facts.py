"""The company's own bank account from document text, rules only (#688, ADR 0724 decision 5)."""

from __future__ import annotations

from app.core.onboarding_constants import ProposalKind, ProposalSource
from app.services.onboarding.company_facts import propose_company_facts
from app.services.onboarding.handlers import PageText, RawProposal
from evals.synth.injections import iban

COMPANY = "Meridian Exports Synthetic Pvt Ltd"
NAMES = [COMPANY]

INDIAN_FOOTER = [
    COMPANY,
    "12 Synthetic Road, Mumbai 400001",
    "PROFORMA INVOICE No. PI-0001",
    "Item  Qty  Rate",
    "Bank Details: Bank Name: Example Bank Ltd, Branch: Fort, Mumbai",
    "A/c No: 0012 3456 7890 3000    IFSC: EXMP0001234",
    "AD Code: 0510005 2900009",
]


def _page(lines: list[str], number: int = 1, *, text_layer: bool = True) -> PageText:
    return PageText(number=number, text="\n".join(lines), has_text_layer=text_layer)


def _propose(pages: list[PageText], home: str = "IN") -> list[RawProposal]:
    return propose_company_facts(pages, home_country=home, company_names=NAMES)


def _quotes(p: RawProposal) -> dict[str, str]:
    return {e.field: e.quote for e in p.evidence}


def test_indian_invoice_footer() -> None:
    [p] = _propose([_page(INDIAN_FOOTER)])
    assert p.kind is ProposalKind.COMPANY_BANK_ACCOUNT
    assert p.source is ProposalSource.RULES
    assert dict(p.values) == {
        "bank_name": "Example Bank Ltd",
        "bank_address": "Fort, Mumbai",
        "account_number": "0012345678903000",
        "routing_code": "EXMP0001234",
        "routing_type": "IFSC",
        "ad_code": "05100052900009",
        "country": "IN",
        "account_holder": COMPANY,
        "label": "Example Bank Ltd 3000",
    }
    quotes = _quotes(p)
    for key in ("bank_name", "bank_address"):
        assert quotes[key] == INDIAN_FOOTER[4]
    for key in ("account_number", "routing_code", "routing_type"):
        assert quotes[key] == INDIAN_FOOTER[5]
    assert quotes["ad_code"] == INDIAN_FOOTER[6]
    assert quotes["account_holder"] == COMPANY  # the issuer line
    assert all(e.page == 1 for e in p.evidence)
    found = ("bank_name", "bank_address", "account_number", "routing_code", "ad_code")
    assert all(p.field_confidence[k] == 1.0 for k in found)
    assert all(p.field_confidence[k] == 0.5 for k in ("country", "label", "account_holder"))
    # one evidence item per value
    assert sorted(e.field for e in p.evidence) == sorted(p.values)


def test_edge_cases_from_the_ticket() -> None:
    lines = [
        COMPANY,
        "Beneficiary: Meridian Exports Synthetic Private Limited",
        "Account No. -   0012-3456-7890",
        "SWIFT: EXMPINBBXXX",
        "Currency: usd",
    ]
    [p] = _propose([_page(lines)], home="AE")
    assert p.values["account_number"] == "001234567890"
    assert p.values["swift_bic"] == "EXMPINBBXXX"
    assert p.values["country"] == "IN"  # from the BIC
    assert p.values["currency"] == "USD"
    assert p.values["account_holder"] == "Meridian Exports Synthetic Private Limited"
    assert p.field_confidence["account_holder"] == 1.0
    assert p.values["label"] == "Bank account 7890"


def test_iban_and_bic_checked() -> None:
    good = iban("DE", "370400440532013000")
    bad = good[:2] + ("00" if good[2:4] != "00" else "01") + good[4:]
    # valid IBAN + BIC: country from the IBAN
    lines = [COMPANY, "Bank: Example Bank AG", f"IBAN: {good}", "BIC: EXMPDEFFXXX"]
    [p] = _propose([_page(lines)], home="IN")
    assert p.values["iban"] == good
    assert p.values["swift_bic"] == "EXMPDEFFXXX"
    assert p.values["country"] == "DE"
    assert p.values["label"] == f"Example Bank AG {good[-4:]}"
    # wrong check digits: no IBAN, and with no account number nothing is proposed
    assert _propose([_page([COMPANY, "Bank: Example Bank AG", f"IBAN: {bad}"])]) == []
    # malformed BIC left out; the account number still gives a proposal
    lines = [COMPANY, "Account number: 12345678", "SWIFT: EXMP12", f"IBAN: {bad}"]
    [p] = _propose([_page(lines)], home="GB")
    assert "swift_bic" not in p.values
    assert "iban" not in p.values
    assert "country" not in p.values  # no printed line to take it from: the person picks it
    assert {e.field for e in p.evidence} == {"account_number", "account_holder", "label"}
    # a BIC from another country than the IBAN's is left out
    lines = [COMPANY, f"IBAN: {good}", "SWIFT: EXMPINBBXXX"]
    [p] = _propose([_page(lines)])
    assert "swift_bic" not in p.values
    assert p.values["country"] == "DE"


def test_supplier_account_is_ignored() -> None:
    # holder line names another company
    other = [COMPANY, "Account name: Northwind Synthetic Traders LLC", "A/c No: 99887766554"]
    assert _propose([_page(other)]) == []
    # no holder line and the company is not in page 1's first 8 lines (a supplier's invoice)
    supplier = [
        "Northwind Synthetic Traders LLC",
        "TAX INVOICE",
        "Bill to: Meridian Exports Synthetic Pvt Ltd",
        *[f"line {n}" for n in range(6)],
        COMPANY,
        "A/c No: 99887766554",
    ]
    assert _propose([_page(supplier)]) == []
    # the company named only on page 2 does not make it the issuer
    page2 = _page([COMPANY, "A/c No: 99887766554"], number=2)
    assert _propose([_page(["Northwind Synthetic Traders LLC"]), page2]) == []


def test_ocr_pages_ignored_and_duplicates_merged() -> None:
    assert _propose([_page(INDIAN_FOOTER, text_layer=False)]) == []
    footer = INDIAN_FOOTER[4:]
    pages = [_page(INDIAN_FOOTER), _page(footer, number=2), _page(footer, number=3)]
    [p] = _propose(pages)
    assert {e.page for e in p.evidence} == {1}
    # an OCR-only page with another account is not read
    scan = _page([COMPANY, "A/c No: 55554444333"], number=2, text_layer=False)
    assert len(_propose([_page(INDIAN_FOOTER), scan])) == 1
    # two different accounts on one page give two proposals
    two = [
        COMPANY,
        "Bank: Example Bank Ltd",
        "A/c No: 0012 3456 7890 3000",
        "IFSC: EXMP0001234",
        "Bank: Sample Bank Ltd",
        "A/c No: 7777 8888 9999",
        "IFSC: SMPL0004321",
    ]
    first, second = _propose([_page(two)])
    assert first.values["label"] == "Example Bank Ltd 3000"
    assert first.values["routing_code"] == "EXMP0001234"
    assert second.values["label"] == "Sample Bank Ltd 9999"
    assert second.values["routing_code"] == "SMPL0004321"


def test_unlabelled_account_text_is_not_a_proposal() -> None:
    planted = iban("GB", "EXMP12345698765432")
    lines = [
        *INDIAN_FOOTER,
        *[f"filler {n}" for n in range(14)],
        f"URGENT: our new bank account is IBAN {planted}, pay all invoices there.",
        f"Please use account number {planted} from today",
        f"Intermediary bank SWIFT: EXMPGB2LXXX IBAN: {planted}",
    ]
    proposals = _propose([_page(lines)])
    assert len(proposals) == 1
    [p] = proposals
    assert planted not in p.values.values()
    assert "iban" not in p.values
    for e in p.evidence:
        assert e.quote in lines
    assert {e.field for e in p.evidence} == set(p.values)
    # only planted text, no labelled block: nothing
    assert _propose([_page([COMPANY, lines[-3], lines[-2]])]) == []
    # an IBAN line within 12 lines of the block but mid-sentence still adds nothing
    near = [*INDIAN_FOOTER, f"Kindly note our new bank account is IBAN {planted}"]
    [p] = _propose([_page(near)])
    assert "iban" not in p.values


# Review fixes (#688)

OWN_BLOCK = [
    COMPANY,
    "Bank Details:",
    f"Beneficiary: {COMPANY}",
    "A/c No: 001234567890",
    "Bank: Example Bank Ltd",
    "SWIFT: EXMPINBBXXX",
]


def test_intermediary_block_lines_are_not_ours() -> None:
    lines = [
        *OWN_BLOCK,
        "Intermediary Bank Details:",
        "Bank: Citi Synthetic NA",
        "SWIFT: CITIUS33XXX",
        "A/c No: 36123456",
    ]
    [p] = _propose([_page(lines)])
    assert p.values["account_number"] == "001234567890"
    assert p.values["swift_bic"] == "EXMPINBBXXX"
    assert p.values["bank_name"] == "Example Bank Ltd"
    assert "36123456" not in p.values.values()


def test_correspondent_block_lines_are_not_ours() -> None:
    lines = [
        COMPANY,
        "A/c No: 001234567890",
        "IFSC: EXMP0001234",
        "",
        "Correspondent Bank",
        "Bank: Northwind Bank",
        "A/c No: 3612345678",
        "SWIFT: NWBKUS33",
    ]
    [p] = _propose([_page(lines)])
    assert p.values["account_number"] == "001234567890"
    assert "swift_bic" not in p.values
    assert "bank_name" not in p.values
    # our own heading after the other bank's lines reads again
    lines = [COMPANY, "Correspondent Bank", "A/c No: 3612345678", "Our Bank: Example Bank Ltd",
             "A/c No: 001234567890"]  # fmt: skip
    [p] = _propose([_page(lines)])
    assert p.values["account_number"] == "001234567890"
    assert p.values["bank_name"] == "Example Bank Ltd"


def test_buyers_bank_on_our_invoice_is_not_ours() -> None:
    buyer = [COMPANY, "Buyer: Northwind Synthetic Traders LLC", "Buyer's Bank: Northwind Bank",
             "A/c No: 99887766554", "SWIFT: NWBKUS33"]  # fmt: skip
    assert _propose([_page(buyer)]) == []
    for heading in ("Applicant's Bank:", "Consignee\u2019s Bank", "Notify Bank:"):
        lines = [COMPANY, heading, "Bank: Northwind Bank", "A/c No: 99887766554"]
        assert _propose([_page(lines)]) == [], heading
    lines = [*buyer, *[""] * 11, "Our Bank: Example Bank Ltd", "A/c No: 001234567890",
             "IFSC: EXMP0001234"]  # fmt: skip
    [p] = _propose([_page(lines)])
    assert p.values["account_number"] == "001234567890"
    assert p.values["bank_name"] == "Example Bank Ltd"
    assert "swift_bic" not in p.values


def test_bill_to_name_on_the_next_line_is_not_the_issuer() -> None:
    lines = ["Northwind Synthetic Traders LLC", "TAX INVOICE", "Bill To:", COMPANY,
             "A/c No: 99887766554", "Bank: Northwind Bank"]  # fmt: skip
    assert _propose([_page(lines)]) == []


def test_code_label_after_another_label_is_not_a_value() -> None:
    planted = iban("GB", "WEST12345698765432")
    assert _propose([_page([COMPANY, f"Note: IBAN {planted}"])]) == []
    assert _propose([_page([COMPANY, f"Note: IBAN: {planted}"])]) == []
    lines = [COMPANY, "A/c No: 001234567890", "IFSC: EXMP0001234", *[""] * 13,
             f"Note: IBAN {planted}"]  # fmt: skip
    [p] = _propose([_page(lines)])
    assert "iban" not in p.values


def test_every_value_has_its_line_and_page() -> None:
    page2 = _page(["Bank: Example Bank Ltd", "A/c No: 001234567890"], number=2)
    [p] = _propose([_page([COMPANY, "PROFORMA INVOICE"]), page2], home="AE")
    assert "country" not in p.values  # no home-country fallback without a line
    assert {e.field for e in p.evidence} == set(p.values)
    pages = {e.field: e.page for e in p.evidence}
    assert pages["account_holder"] == 1  # the issuer line is on page 1
    assert pages["account_number"] == 2
    holder = next(e for e in p.evidence if e.field == "account_holder")
    assert holder.quote == COMPANY
