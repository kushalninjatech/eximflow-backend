"""Beneficiary certificate statements from LC clauses and buyer wording (ADR 0124). Pure."""

from __future__ import annotations

import pytest

from app.services.compose.certificates import Clause, certificate, certified_part, title_key

SENT = (
    "BENEFICIARY'S CERTIFICATE CERTIFYING THAT ONE SET OF NON-NEGOTIABLE DOCUMENTS HAS BEEN"
    " SENT TO THE APPLICANT WITHIN 5 DAYS AFTER SHIPMENT."
)


@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        (
            SENT,
            "ONE SET OF NON-NEGOTIABLE DOCUMENTS HAS BEEN SENT TO THE APPLICANT WITHIN 5 DAYS AFTER SHIPMENT",
        ),
        ("BENEFICIARY'S STATEMENT STATING THAT GOODS ARE BRAND NEW;", "GOODS ARE BRAND NEW"),
        (
            "BENEFICIARY CERTIFICATE CONFIRMING THAT  THE\\nVESSEL IS NOT OLDER THAN 25 YEARS",
            "THE\\nVESSEL IS NOT OLDER THAN 25 YEARS",
        ),
        (
            "Beneficiary's declaration declaring that no Israeli content is included.",
            "no Israeli content is included",
        ),
        ("BENEFICIARY'S CERTIFICATE TO THE EFFECT THAT ALL TERMS ARE MET", "ALL TERMS ARE MET"),
        (
            "BENEFICIARY'S CERTIFICATE MUST ALSO CERTIFY THAT GOODS ARE OF INDIAN ORIGIN.",
            "GOODS ARE OF INDIAN ORIGIN",
        ),
        ("BENEFICIARY'S CERTIFICATE IN DUPLICATE", None),
        ("BENEFICIARY'S CERTIFICATE STATING LC NUMBER", None),
        ("BENEFICIARY'S CERTIFICATE CERTIFYING THAT .", None),
    ],
)
def test_certified_part_is_the_credits_words_after_that(clause: str, expected: str | None) -> None:
    got = certified_part(clause.replace("\\\\n", "\\n"))
    assert got == (expected.replace("\\\\n", " ") if expected else None)


def test_certified_part_is_capped() -> None:
    part = certified_part("BENEFICIARY'S CERTIFICATE CERTIFYING THAT " + "X" * 5000)
    assert part is not None
    assert len(part) == 3800


@pytest.mark.parametrize(
    ("clauses", "key"),
    [
        ([SENT], "bc.title_certificate"),
        (["BENEFICIARY'S SIGNED STATEMENT STATING THAT X"], "bc.title_statement"),
        (["BENEFICIARIES DECLARATION DECLARING THAT X"], "bc.title_declaration"),
        (["A CERTIFICATE FROM THE SELLER"], "bc.title_certificate"),
        ([], "bc.title_certificate"),
    ],
)
def test_title_follows_the_credits_name(clauses: list[str], key: str) -> None:
    assert title_key(clauses) == key


def test_statements_from_46a_47a_and_the_buyer_in_order_without_repeats() -> None:
    cert = certificate(
        document_clauses=[
            Clause(1, "SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS", ("CI",)),
            Clause(3, SENT, ("BC",)),
            Clause(4, "BENEFICIARY'S CERTIFICATE IN DUPLICATE", ("BC",)),
        ],
        conditions=[
            Clause(1, "BENEFICIARY'S CERTIFICATE MUST CERTIFY THAT GOODS ARE NEW.", ("BC",)),
            Clause(2, "ALL DOCUMENTS MUST SHOW THE LC NUMBER", ("ALL",)),
            Clause(3, "INSURANCE CERTIFICATE CERTIFYING THAT COVER IS 110 PCT", ("INS",)),
        ],
        buyer_wording=[
            "we hereby certify that goods are new\n\n  We certify   no wood was used.  ",
        ],
        language="en",
    )
    assert cert is not None
    assert cert.title == "BENEFICIARY'S CERTIFICATE"
    assert [(s.source, s.reference) for s in cert.statements] == [
        ("lc_46a", "46A 3"),
        ("lc_47a", "47A 1"),
        ("buyer", None),
    ]
    assert cert.statements[0].text == (
        "WE HEREBY CERTIFY THAT ONE SET OF NON-NEGOTIABLE DOCUMENTS HAS BEEN SENT TO THE"
        " APPLICANT WITHIN 5 DAYS AFTER SHIPMENT."
    )
    assert cert.statements[0].clause == SENT
    # The buyer's first line repeats the 47A statement (case and full stop aside): printed once.
    assert cert.statements[2].text == "We certify no wood was used."


def test_nothing_to_certify_is_none() -> None:
    assert (
        certificate(
            document_clauses=[Clause(2, "BENEFICIARY'S CERTIFICATE IN DUPLICATE", ("BC",))],
            conditions=[],
            buyer_wording=["", "   "],
            language="en",
        )
        is None
    )
