"""Draft with AI part 1b (#604), the pure parts: the `message` kind, multi-line parsing, the
generated-text checks, the WhatsApp narrowing (`skip`), the vision reading checks and the vision
reader's messages."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.drafts import checks
from app.ai.drafts.checks import VISION_CONFIDENCE_CAP, Evidence, Offer, SourceBlock
from app.ai.drafts.kinds import MESSAGE, PARTY, QUOTATION, DraftKind, Parser, spec_for
from app.ai.readers.base import CLOSE_TAG, OPEN_TAG
from app.ai.readers.form_draft import (
    INSTRUCTION_HEADER,
    MAX_VISION_PAGES,
    FormDraftReader,
    FormDraftVisionReader,
    draft_input,
    output_type_for,
    vision_input,
)
from app.ai.schemas.form_draft import FormDraft
from app.clients.llm.base import ImagePart, TextPart
from app.schemas.messaging import MessageCreate

SOURCE = (
    "Subject: Sorbitol 70% for January\n\n"
    "Dear team, please confirm you can ship 20 MT Sorbitol 70% solution in January, "
    "1,200 drums if possible. Our site: https://rheinfeld.example/rfq. "
    "Reply to anna@rheinfeld.example."
)
MSG = SourceBlock(
    "msg:1",
    "message",
    SOURCE,
    "Email from Rheinfeld Chemie, 28 Nov",
    message_id=str(uuid.uuid4()),
)
DOC = str(uuid.uuid4())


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


def body_offer(text: str) -> Offer:
    return Offer("body", text, 0.9, [Evidence(kind="message", source_label="x", quote="20 MT")])


# ---------------------------------------------------------------- the kind


def test_message_kind_is_generated_and_validates_with_a_partial_current() -> None:
    spec = spec_for(DraftKind.MESSAGE)
    assert spec is MESSAGE
    assert spec.generated
    assert not QUOTATION.generated
    assert spec.read_paths() == ["subject", "body"]
    assert spec.create_schema is MessageCreate
    assert spec.form_label("subject") == "Subject"
    assert spec.form_label("body") == "Message text"
    assert spec.read_field("body") is not None
    assert spec.read_field("body").parser is Parser.MULTILINE  # type: ignore[union-attr]
    # The composer's partial values: only the offered paths are judged.
    kept, invalid = checks.merge_and_validate(
        MessageCreate,
        {"channel": "email", "subject": "", "body": ""},
        [body_offer("Dear Ms Weber,\n\nWe can ship 20 MT."), Offer("subject", "Re: RFQ", 0.9, [])],
    )
    assert [o.path for o in kept] == ["body", "subject"]
    assert invalid == []
    kept, invalid = checks.merge_and_validate(
        MessageCreate, {"channel": "email"}, [Offer("subject", "x" * 301, 0.9, [])]
    )
    assert kept == []
    assert [(g.path, g.reason) for g in invalid] == [("subject", "invalid_value")]


# ---------------------------------------------------------------- AC2 (hermetic)


def test_ac2_narrowed_without_subject() -> None:
    skip = {"subject"}
    paths = [p for p in MESSAGE.read_paths() if p not in skip]
    out = output_type_for(paths, ["msg:1"])
    out.model_validate({"fields": [field("body", "Hello", "20 MT")], "missing": []})
    for bad in (
        {"fields": [field("subject", "Re: RFQ", "Sorbitol")], "missing": []},
        {"fields": [], "missing": ["subject"]},
    ):
        with pytest.raises(ValidationError):
            out.model_validate(bad)
    # `read(..., skip=)`: a skipped path is neither offered nor missing, even if it slipped in.
    draft = FormDraft.model_validate(
        {"fields": [field("subject", "Re: RFQ", "Sorbitol 70% for January")], "missing": []}
    )
    reading = checks.read(MESSAGE, draft, [MSG], skip=skip)
    assert reading.offers == {}
    assert [(g.path, g.reason) for g in reading.gaps] == [("body", "not_stated")]
    # Without `skip` (email) both paths are judged as before.
    reading = checks.read(MESSAGE, draft, [MSG])
    assert set(reading.offers) == {"subject"}
    assert [(g.path, g.reason) for g in reading.gaps] == [("body", "not_stated")]
    # The channel is trusted context, next to the kind.
    data = draft_input("message", [MSG], channel="whatsapp")
    assert data.context == {"kind": "message", "channel": "whatsapp"}
    assert draft_input("contact", [MSG]).context == {"kind": "contact"}


# ---------------------------------------------------------------- AC3 (hermetic)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("Dear Ms Weber,\r\n\r\nThanks.  \r\nRegards", "Dear Ms Weber,\n\nThanks.\nRegards"),
        ("A\n\n\n\n\nB", "A\n\nB"),
        ("  \n Hello \n\n", "Hello"),
        ("Line one   \nLine  two", "Line one\nLine  two"),
        (" \r\n \n ", None),
        ("", None),
    ],
)
def test_ac3_multiline_parsing(raw: str, want: str | None) -> None:
    assert checks.parse_value(Parser.MULTILINE, raw) == want
    # TEXT is unchanged: it still joins lines.
    assert checks.parse_value(Parser.TEXT, "a\nb") == "a b"


@pytest.mark.parametrize(
    ("text", "instruction", "reason"),
    [
        # Every number, link and e-mail address is in the source (1,200 == 1200).
        (
            "We can ship 20 MT in January, 1200 drums. See https://rheinfeld.example/rfq. "
            "Write to Anna@Rheinfeld.example.",
            None,
            None,
        ),
        ("We can ship 20 MT at USD 812.50 per MT.", None, "unsupported_fact"),
        ("We can ship 25 MT.", None, "unsupported_fact"),
        # Numbers compare whole: 7 is not 70 (from "70%"), 2 is not 20, 26 is not 2026.
        ("We can ship 20 MT of Sorbitol 7% solution.", None, "unsupported_fact"),
        ("We can ship 2 MT in January.", None, "unsupported_fact"),
        ("We can ship 20 MT on 26 January.", "Ship in January 2026", "unsupported_fact"),
        ("We can ship 20 MT of Sorbitol 70% solution.", None, None),
        ("Pay at http://evil.example now.", None, "unsupported_fact"),
        ("Pay at www.evil.example.", None, "unsupported_fact"),
        ("Write to sales@evil.example.", None, "unsupported_fact"),
        # A fact the person's instruction gives is fine (a date, a figure).
        ("We can ship 20 MT on 15 Jan.", "Say we ship on 15 Jan", None),
        ("We can ship 20 MT, ETD 15 Jan.", None, "unsupported_fact"),
        # Bank details are never drafted, even when the source states them.
        ("Please pay to IBAN DE89 3704 0044 0532 0130 00.", None, "invalid_value"),
        ("Please pay to account 12345678 at our bank.", None, "invalid_value"),
    ],
)
def test_ac3_generated_text_checks(text: str, instruction: str | None, reason: str | None) -> None:
    offers = {"body": body_offer(text)}
    blocks = [MSG, SourceBlock("bank", "text", "IBAN DE89 3704 0044 0532 0130 00", "x")]
    gaps = checks.check_generated(offers, blocks, instruction)
    if reason is None:
        assert gaps == []
        assert "body" in offers
    else:
        assert [(g.path, g.reason) for g in gaps] == [("body", reason)]
        assert offers == {}


def test_ac3_generated_quotes_must_be_in_the_source() -> None:
    draft = FormDraft.model_validate(
        {
            "fields": [
                field("subject", "Re: Sorbitol 70% for January", "Sorbitol 70% for January"),
                field("body", "Dear Anna,\n\nYes, 20 MT in January.", "30 MT in March"),
            ],
            "missing": [],
        }
    )
    reading = checks.read(MESSAGE, draft, [MSG])
    assert set(reading.offers) == {"subject"}
    assert [(g.path, g.reason) for g in reading.gaps] == [("body", "evidence_not_found")]
    assert checks.stated_facts("1,200 drums at http://X.example/a), b@C.example.") == [
        "1200",
        "http://x.example/a",
        "b@c.example",
    ]


# ---------------------------------------------------------------- AC5 (hermetic)


def test_ac5_vision_reading_checks() -> None:
    ref = f"doc:{DOC}"
    labels = {1: "card.jpg, page 1 (image)", 2: "card.jpg, page 2 (image)"}
    draft = FormDraft.model_validate(
        {
            "fields": [
                field(
                    "legal_name", "Harborline Imports Inc.", "HARBORLINE IMPORTS INC.", ref, page=1
                ),
                field("display_name", "Harborline", "Harborline", ref, page=7, confidence=0.4),
                # The value is not in its quote: 12,450 vs 12,460.
                field("tax_ids.0.value", "12,450", "VAT 12,460", ref, page=1),
                # Another source's quote is dropped.
                field("website", "harborline.example", "harborline.example", "doc:other", page=1),
                # Doesn't parse.
                field("country", "Atlantis", "Atlantis", ref, page=2),
                field("email_domains.0", None, "n/a", ref),
            ],
            "missing": ["tax_ids.0.type"],
        }
    )
    reading = checks.read_vision(
        PARTY, draft, document_id=DOC, labels=labels, unpaged_label="card.jpg (image)"
    )
    assert set(reading.offers) == {"legal_name", "display_name"}
    legal = reading.offers["legal_name"]
    assert legal.confidence == VISION_CONFIDENCE_CAP == 0.6
    [ev] = legal.evidence
    assert (ev.kind, ev.page, ev.bbox, ev.verified) == ("document", 1, None, False)
    assert ev.document_id == DOC
    assert ev.quote == "HARBORLINE IMPORTS INC."
    assert ev.source_label == "card.jpg, page 1 (image)"
    display = reading.offers["display_name"]
    assert display.confidence == 0.4  # below the cap: kept
    assert display.evidence[0].page is None  # page 7 was not sent
    assert display.evidence[0].source_label == "card.jpg (image)"
    reasons = {g.path: g.reason for g in reading.gaps}
    assert reasons["tax_ids.0.value"] == "evidence_not_found"
    assert reasons["website"] == "evidence_not_found"
    assert reasons["country"] == "invalid_value"
    assert reasons["email_domains.0"] == "not_stated"
    assert reasons["tax_ids.0.type"] == "not_stated"
    # Bank details read from an image are never offered.
    bank = FormDraft.model_validate(
        {
            "fields": [
                field(
                    "legal_name",
                    "Account 12345678 Harborline",
                    "Account 12345678 Harborline",
                    ref,
                    page=1,
                )
            ],
            "missing": [],
        }
    )
    got = checks.read_vision(PARTY, bank, document_id=DOC, labels=labels)
    assert got.offers == {}
    assert [(g.path, g.reason) for g in got.gaps if g.path == "legal_name"] == [
        ("legal_name", "invalid_value")
    ]
    # Text evidence keeps `verified=True` by default.
    assert Evidence(kind="message", source_label="x").verified is True


def test_ac5_vision_reader_messages() -> None:
    pages = [(n, f"png-{n}".encode()) for n in range(14, 0, -1)]
    data = vision_input(DOC, pages, kind="party")
    assert len(data.items) == MAX_VISION_PAGES == 10
    assert [item.ref for item in data.items] == [f"doc:{DOC}#p{n}" for n in range(1, 11)]
    assert data.context == {"kind": "party"}
    reader = FormDraftVisionReader.__new__(FormDraftVisionReader)
    assert FormDraftVisionReader.task == "form_draft_vision"
    assert FormDraftReader.task == "form_draft_text"
    msg = reader.build_messages(data, nonce="n1", instruction="Only the company")[0]
    parts = list(msg.parts)
    images = [i for i, p in enumerate(parts) if isinstance(p, ImagePart)]
    assert len(images) == 10
    for i in images:
        opening, closing = parts[i - 1], parts[i + 1]
        assert isinstance(opening, TextPart)
        assert isinstance(closing, TextPart)
        assert opening.text.startswith(f"{OPEN_TAG} id=n1")
        assert f'source="doc:{DOC}"' in opening.text
        assert closing.text == f"{CLOSE_TAG} id=n1>>>"
        assert parts[i].media_type == "image/png"  # type: ignore[union-attr]
    trusted = parts[-2]
    assert isinstance(trusted, TextPart)
    assert trusted.text.startswith(INSTRUCTION_HEADER)
    assert "Only the company" in trusted.text
    assert max(images) < len(parts) - 2  # the instruction comes after every image block
    last = parts[-1]
    assert isinstance(last, TextPart)
    assert last.text == FormDraftVisionReader.instruction
