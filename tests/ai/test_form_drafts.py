"""Draft with AI, the pure parts (#94): kinds and their paths, quote checks, parsing, tax ids,
phone numbers, the create-schema check, the narrowed output and the reader's messages."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.drafts import checks
from app.ai.drafts.checks import Evidence, Offer, SourceBlock
from app.ai.drafts.kinds import KINDS, PARTY, QUOTATION, DraftKind, Parser, expand, generic
from app.ai.readers.base import CLOSE_TAG, OPEN_TAG
from app.ai.readers.form_draft import (
    INSTRUCTION_HEADER,
    FormDraftReader,
    draft_input,
    output_type_for,
)
from app.ai.router.selector import schema_root
from app.ai.schemas.form_draft import FormDraft
from app.clients.llm.base import TextPart
from app.core.evidence import WordBox
from app.schemas.party import ContactCreate, PartyCreate

MSG = SourceBlock(
    "msg:1",
    "message",
    "Subject: RFQ\n\nPlease quote CIF   Hamburg for 20 MT Sorbitol 70% solution.",
    "Email from Rheinfeld Chemie, 28 Nov",
    message_id=str(uuid.uuid4()),
)


def page(number: int, *lines: str) -> SourceBlock:
    words: list[WordBox] = []
    for ln, text in enumerate(lines):
        for i, w in enumerate(text.split()):
            words.append(WordBox(w, 0.1 * i, 0.05 * ln, 0.1 * i + 0.08, 0.05 * ln + 0.04, ln))
    return SourceBlock(
        "doc:9",
        "document",
        "\n".join(lines),
        f"RFQ.pdf, page {number}",
        page=number,
        words=tuple(words),
        document_id=str(uuid.uuid4()),
    )


def field(
    path: str, value: str | None, quote: str, ref: str = "msg:1", **kw: Any
) -> dict[str, Any]:
    return {
        "path": path,
        "value": value,
        "confidence": kw.pop("confidence", 0.9),
        "evidence": [{"source_ref": ref, "page": kw.pop("page", None), "quote": quote}],
        "reasoning": None,
    }


def offer(path: str, value: str) -> Offer:
    return Offer(path, value, 0.9, [Evidence(kind="text", source_label="Pasted text", quote=value)])


# ---------------------------------------------------------------- kinds


def test_kinds_and_paths() -> None:
    assert set(KINDS) >= {
        DraftKind.QUOTATION,
        DraftKind.PARTY,
        DraftKind.CONTACT,
        DraftKind.MESSAGE,
    }
    paths = QUOTATION.read_paths()
    assert "lines.0.product" in paths
    assert "lines.19.unit" in paths
    assert "lines.20.unit" not in paths
    # The model can never name a price, an id or a bank field.
    for banned in ("unit_price", "price", "product_id", "customer_id", "iban", "bank"):
        assert not any(banned in p for p in paths), banned
    assert len(paths) == 5 + 4 * 20
    assert expand("tax_ids.*.type", PARTY.list_limits)[-1] == "tax_ids.4.type"
    assert expand("email_domains.*", PARTY.list_limits) == [f"email_domains.{n}" for n in range(5)]
    assert generic("lines.12.quantity") == "lines.*.quantity"
    assert QUOTATION.form_path("lines.3.product") == "lines.3.description"
    assert QUOTATION.form_label("lines.3.unit_price") == "Unit price"
    for spec in KINDS.values():
        for p, _ in spec.form_fields:
            assert "agent" not in spec.form_label(p).lower()


# ---------------------------------------------------------------- evidence


def test_quotes_are_found_in_message_text_and_on_page_words() -> None:
    assert checks.quote_found("please quote cif hamburg", MSG.text)
    assert not checks.quote_found("quote FOB Hamburg", MSG.text)
    ev = checks.locate("CIF Hamburg", "msg:1", None, [MSG])
    assert ev is not None
    assert ev.kind == "message"
    assert ev.message_id == MSG.message_id
    p1, p2 = page(1, "Request for quotation"), page(2, "Gross weight 12,450 KGS", "Thanks")
    found = checks.locate("12,450 KGS", "doc:9", 1, [p1, p2])
    assert found is not None
    assert (found.kind, found.page) == ("document", 2)
    assert found.bbox is not None
    assert len(found.bbox) == 4
    # No fuzzy matching: 12,460 is not 12,450.
    assert checks.locate("12,460 KGS", "doc:9", 2, [p1, p2]) is None
    # A quote is only checked against the block it names.
    assert checks.locate("CIF Hamburg", "doc:9", None, [MSG, p1]) is None


# ---------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("parser", "raw", "want"),
    [
        (Parser.DECIMAL, "20,000", "20000"),
        (Parser.DECIMAL, "twenty", None),
        (Parser.DATE, "31 Jan 2027", "2027-01-31"),
        (Parser.DATE, "soon", None),
        (Parser.CURRENCY, "EUR", "EUR"),
        (Parser.CURRENCY, "euro", None),
        (Parser.COUNTRY, "DE", "DE"),
        (Parser.UPPER, " cif ", "CIF"),
        (Parser.EMAIL, "Anna@Rheinfeld.example", "anna@rheinfeld.example"),
        (Parser.EMAIL, "anna at rheinfeld", None),
        (Parser.DOMAIN, "@Rheinfeld.example", "rheinfeld.example"),
        (Parser.PHONE, "+49 (0)40 1234-5678", "+4904012345678"),
        (Parser.PHONE, "040 1234 5678", None),
        (Parser.TEXT, "  Sorbitol   70% ", "Sorbitol 70%"),
    ],
)
def test_values_are_parsed_by_code(parser: Parser, raw: str, want: str | None) -> None:
    assert checks.parse_value(parser, raw) == want


def test_phone_cleanup_keeps_plus_and_digits_only() -> None:
    assert checks.clean_phone("+44 20 7946 0958") == "+442079460958"
    assert checks.clean_phone("+0 123") is None


# ---------------------------------------------------------------- AC3


def test_ac3_checks_move_to_missing() -> None:
    blocks = [MSG, page(1, "Gross weight 12,450 KGS")]
    draft = FormDraft.model_validate(
        {
            "fields": [
                field("incoterm", "CIF", "quote CIF Hamburg"),
                field("currency", "EUR", "in euros please"),  # not in the source
                field("lines.0.quantity", "twenty", "20 MT"),  # does not parse
                field("lines.0.unit", "KGS", "12,460 KGS", ref="doc:9", page=1),  # wrong number
                field("lines.0.product", "Sorbitol 70% solution", "Sorbitol 70% solution"),
            ],
            "missing": ["valid_until"],
        }
    )
    reading = checks.read(QUOTATION, draft, blocks)
    assert set(reading.offers) == {"incoterm", "lines.0.product"}
    reasons = {g.path: g.reason for g in reading.gaps}
    assert reasons["currency"] == "evidence_not_found"
    assert reasons["lines.0.quantity"] == "invalid_value"
    assert reasons["lines.0.unit"] == "evidence_not_found"
    assert reasons["valid_until"] == "not_stated"
    # Scalar paths the model neither offered nor listed are not stated either.
    assert reasons["payment_terms"] == "not_stated"

    # Tax ids: the pack's verdict; INVALID drops both paths, else its normalised value.
    offers = {
        "country": offer("country", "DE"),
        "tax_ids.0.type": offer("tax_ids.0.type", "VAT"),
        "tax_ids.0.value": offer("tax_ids.0.value", "DE 123456788"),
        "tax_ids.1.type": offer("tax_ids.1.type", "VAT"),
        "tax_ids.1.value": offer("tax_ids.1.value", "DE 123456789"),
    }
    gaps = checks.check_tax_ids(offers, None, 5)
    assert offers["tax_ids.0.value"].value == "DE123456788"
    assert {(g.path, g.reason) for g in gaps} == {
        ("tax_ids.1.type", "tax_id_invalid"),
        ("tax_ids.1.value", "tax_id_invalid"),
    }

    # The create schema: an error on an offered path drops it; others (required fields the
    # person hasn't filled, a root rule) are ignored.
    kept, invalid = checks.merge_and_validate(
        PartyCreate,
        {"roles": []},
        [offer("legal_name", "Rheinfeld Chemie GmbH"), offer("website", "x" * 400)],
    )
    assert [o.path for o in kept] == ["legal_name"]
    assert [(g.path, g.reason) for g in invalid] == [("website", "invalid_value")]
    kept, invalid = checks.merge_and_validate(ContactCreate, {}, [offer("name", "Anna Weber")])
    assert [o.path for o in kept] == ["name"]
    assert invalid == []
    kept, invalid = checks.merge_and_validate(
        QUOTATION.create_schema,
        {"lines": []},
        [offer("lines.0.quantity", "-5"), offer("lines.0.unit", "MT")],
    )
    assert [o.path for o in kept] == ["lines.0.unit"]
    assert [g.path for g in invalid] == ["lines.0.quantity"]


def test_filled_paths_are_detected() -> None:
    current: dict[str, Any] = {"currency": "EUR", "incoterm": "", "lines": [{"unit": "KGM"}]}
    assert checks.is_filled(current, "currency")
    assert not checks.is_filled(current, "incoterm")
    assert checks.is_filled(current, "lines.0.unit")
    assert not checks.is_filled(current, "lines.1.unit")
    assert not checks.is_filled(None, "currency")


# ---------------------------------------------------------------- narrowed output and reader


def test_output_is_narrowed_to_the_kind_and_the_sources() -> None:
    out = output_type_for(QUOTATION.read_paths(), ["msg:1", "msg:1"])
    assert schema_root(out) is FormDraft
    ok = {"fields": [field("incoterm", "CIF", "CIF")], "missing": ["valid_until"]}
    out.model_validate(ok)
    for bad in (
        {"fields": [field("lines.0.unit_price", "1.00", "USD 1.00")], "missing": []},
        {"fields": [field("customer_id", "x", "ACME")], "missing": []},
        {"fields": [field("incoterm", "CIF", "CIF", ref="doc:2")], "missing": []},
        {"fields": [], "missing": ["bank_account"]},
        {"fields": [{**field("incoterm", "CIF", "CIF"), "evidence": []}], "missing": []},
    ):
        with pytest.raises(ValidationError):
            out.model_validate(bad)


def test_reader_keeps_the_instruction_outside_the_data_blocks() -> None:
    reader = FormDraftReader.__new__(FormDraftReader)
    data = draft_input("quotation", [MSG, page(1, "Sorbitol")])
    msg = reader.build_messages(data, nonce="n1", instruction="Use the EU price list")[0]
    texts = [p.text for p in msg.parts if isinstance(p, TextPart)]
    assert texts[0].startswith("Trusted context")
    assert "kind: quotation" in texts[0]
    blocks = [t for t in texts if t.startswith(OPEN_TAG)]
    assert len(blocks) == 2
    assert 'source="msg:1"' in blocks[0]
    assert 'source="doc:9"' in blocks[1]
    assert blocks[1].split("\n")[1] == "[page 1]"
    trusted = texts[-2]
    assert trusted.startswith(INSTRUCTION_HEADER)
    assert "Use the EU price list" in trusted
    assert CLOSE_TAG not in trusted
    assert "Use the EU price list" not in "".join(blocks)
    assert texts[-1] == FormDraftReader.instruction
    # Without an instruction nothing is added.
    plain = reader.build_messages(data, nonce="n1")[0]
    assert len(plain.parts) == len(msg.parts) - 1


def test_tax_ids_are_checked_against_the_persons_country_and_type() -> None:
    # The person chose FR; the model read DE: the DE number is checked as a French VAT id.
    offers = {
        "country": offer("country", "DE"),
        "tax_ids.0.value": offer("tax_ids.0.value", "DE 123456788"),
    }
    gaps = checks.check_tax_ids(offers, {"country": "FR", "tax_ids": [{"type": "VAT"}]}, 5)
    assert [(g.path, g.reason) for g in gaps] == [("tax_ids.0.value", "tax_id_invalid")]
    # With the person's DE the same number passes.
    offers = {"tax_ids.0.value": offer("tax_ids.0.value", "DE 123456788")}
    assert checks.check_tax_ids(offers, {"country": "DE", "tax_ids": [{"type": "VAT"}]}, 5) == []
    assert offers["tax_ids.0.value"].value == "DE123456788"
