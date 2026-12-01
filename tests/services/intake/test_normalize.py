"""Provider payloads to `NormalizedMessage`, HTML to text, previews, language guess."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.integration_constants import IntegrationProvider, ThreadChannel
from app.services.intake.html_text import html_to_text, preview
from app.services.intake.normalize import (
    NormalizeError,
    addresses,
    detect_language,
    forwarded_original_sender,
    normalize,
    parse_timestamp,
    participants,
)


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def gmail_event(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "message_id": "18c1f0a2b3",
        "thread_id": "18c1f0a2b0",
        "sender": "Anna Keller <Anna.Keller@rhein-chemie.example>",
        "to": "ops@meridian.example, finance@meridian.example",
        "subject": "BL draft for EXP-0418",
        "message_text": "Please find attached the BL draft.",
        "message_timestamp": "2026-11-30T09:15:00Z",
        "attachment_list": [
            {
                "filename": "BL draft.pdf",
                "mimeType": "application/pdf",
                "attachmentId": "att-1",
                "size": 1024,
            }
        ],
        "payload": {
            "headers": [
                {"name": "Message-ID", "value": "<abc@mail.example>"},
                {"name": "Cc", "value": "Ravi <ravi@gujarat-solvents.example>"},
                {"name": "Authentication-Results", "value": "spf=pass"},
                {"name": "X-Tracking", "value": "drop me"},
            ],
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": b64("plain")}},
                {
                    "mimeType": "text/html",
                    "body": {"data": b64("<p>Please find <b>attached</b></p>")},
                },
            ],
        },
    }
    data.update(overrides)
    return data


def test_gmail_event() -> None:
    msg = normalize(IntegrationProvider.GMAIL, gmail_event())
    assert msg.channel is ThreadChannel.EMAIL
    assert msg.provider_message_id == "18c1f0a2b3"
    assert msg.external_thread_id == "18c1f0a2b0"
    assert msg.from_address == "anna.keller@rhein-chemie.example"
    assert msg.from_name == "Anna Keller"
    assert msg.to == ("ops@meridian.example", "finance@meridian.example")
    assert msg.cc == ("ravi@gujarat-solvents.example",)
    assert msg.sent_at == datetime(2026, 11, 30, 9, 15, tzinfo=UTC)
    assert msg.text == "Please find attached the BL draft."
    assert msg.html == "<p>Please find <b>attached</b></p>"
    assert msg.headers == {"message-id": "<abc@mail.example>", "authentication-results": "spf=pass"}
    (att,) = msg.attachments
    assert (att.filename, att.mime_type, att.provider_ref, att.size) == (
        "BL draft.pdf",
        "application/pdf",
        "att-1",
        1024,
    )
    assert msg.is_forwarded is False
    assert msg.language == "en"
    assert participants(msg)[0] == "anna.keller@rhein-chemie.example"


def test_gmail_falls_back_to_html_text() -> None:
    msg = normalize(IntegrationProvider.GMAIL, gmail_event(message_text=""))
    assert msg.text == "Please find attached"


def test_gmail_without_id_is_rejected() -> None:
    with pytest.raises(NormalizeError):
        normalize(IntegrationProvider.GMAIL, {"subject": "x"})


def test_forwarded_email_keeps_the_original_sender() -> None:
    body = "FYI\n\n---------- Forwarded message ---------\nFrom: Billing <billing@rheinchemie.example>\nSubject: bank"
    msg = normalize(
        IntegrationProvider.GMAIL,
        gmail_event(subject="Fwd: new bank details", message_text=body, attachment_list=[]),
    )
    assert msg.is_forwarded is True
    assert msg.forwarded_by == "anna.keller@rhein-chemie.example"
    assert msg.original_from == "billing@rheinchemie.example"


def test_outlook_event_without_body_needs_a_fetch() -> None:
    msg = normalize(
        IntegrationProvider.OUTLOOK,
        {
            "event_type": "created",
            "id": "AAMk-1",
            "outlook_message": {"subject": "Booking 8812345"},
        },
    )
    assert msg.provider_message_id == "AAMk-1"
    assert msg.needs_fetch is True


def test_outlook_full_graph_message() -> None:
    graph = {
        "id": "AAMk-1",
        "conversationId": "conv-9",
        "subject": "Booking confirmation",
        "from": {"emailAddress": {"name": "Line", "address": "Booking@Line.example"}},
        "toRecipients": [{"emailAddress": {"address": "ops@meridian.example"}}],
        "ccRecipients": [],
        "receivedDateTime": "2026-11-30T10:00:00Z",
        "body": {
            "contentType": "html",
            "content": "<div>Booking No. 8812345</div><script>x</script>",
        },
        "internetMessageId": "<m@line.example>",
        "attachments": [
            {
                "id": "a1",
                "name": "conf.pdf",
                "contentType": "application/pdf",
                "size": 3,
                "contentBytes": "YWJj",
            }
        ],
    }
    msg = normalize(IntegrationProvider.OUTLOOK, graph)
    assert msg.needs_fetch is False
    assert msg.external_thread_id == "conv-9"
    assert msg.from_address == "booking@line.example"
    assert msg.text == "Booking No. 8812345"
    assert msg.headers["message-id"] == "<m@line.example>"
    assert msg.attachments[0].content == b"abc"


def wa_message(**overrides: Any) -> dict[str, Any]:
    message: dict[str, Any] = {
        "from": "971501234567",
        "id": "wamid.HBg1",
        "timestamp": "1764496800",
        "type": "text",
        "text": {"body": "Container CSQU3054383 loaded"},
    }
    message.update(overrides)
    return {
        "contacts": [{"profile": {"name": "Omar"}, "wa_id": "971501234567"}],
        "metadata": {"display_phone_number": "919820012345", "phone_number_id": "1234"},
        "messages": [message],
    }


def test_whatsapp_text_message() -> None:
    msg = normalize(IntegrationProvider.WHATSAPP, wa_message())
    assert msg.channel is ThreadChannel.WHATSAPP
    assert msg.from_address == "+971501234567"
    assert msg.from_name == "Omar"
    assert msg.to == ("+919820012345",)
    assert msg.external_thread_id == "+971501234567"
    assert msg.sent_at == datetime.fromtimestamp(1764496800, UTC)
    assert msg.text == "Container CSQU3054383 loaded"


def test_whatsapp_document_message() -> None:
    msg = normalize(
        IntegrationProvider.WHATSAPP,
        wa_message(
            type="document",
            text=None,
            document={
                "filename": "invoice.pdf",
                "mime_type": "application/pdf",
                "id": "media-9",
                "caption": "Invoice",
            },
        ),
    )
    assert msg.text == "Invoice"
    assert msg.attachments[0].provider_ref == "media-9"
    assert msg.attachments[0].filename == "invoice.pdf"


def test_whatsapp_image_gets_a_filename() -> None:
    msg = normalize(
        IntegrationProvider.WHATSAPP,
        wa_message(type="image", text=None, image={"mime_type": "image/jpeg", "id": "m1"}),
    )
    assert msg.attachments[0].filename.endswith(".jpeg")


def test_whatsapp_forwarded_message_starts_its_own_thread() -> None:
    msg = normalize(IntegrationProvider.WHATSAPP, wa_message(context={"forwarded": True}))
    assert msg.is_forwarded is True
    assert msg.forwarded_by == "+971501234567"
    assert msg.external_thread_id is None


def test_whatsapp_without_sender_is_rejected() -> None:
    with pytest.raises(NormalizeError):
        normalize(IntegrationProvider.WHATSAPP, {"messages": [{"id": "x"}]})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-11-30T09:15:00Z", datetime(2026, 11, 30, 9, 15, tzinfo=UTC)),
        ("2026-11-30T09:15:00", datetime(2026, 11, 30, 9, 15, tzinfo=UTC)),
        ("Mon, 30 Nov 2026 09:15:00 +0000", datetime(2026, 11, 30, 9, 15, tzinfo=UTC)),
        (1796030100, datetime(2026, 11, 30, 9, 15, tzinfo=UTC)),
        ("1796030100000", datetime(2026, 11, 30, 9, 15, tzinfo=UTC)),
        ("", None),
        (None, None),
        ("not a date", None),
    ],
)
def test_parse_timestamp(value: object, expected: datetime | None) -> None:
    assert parse_timestamp(value) == expected


def test_addresses_parses_lists_and_dedupes() -> None:
    assert addresses(["A <a@x.example>", "a@x.example", "bad"]) == ("a@x.example",)


def test_forwarded_original_sender_multilingual() -> None:
    assert forwarded_original_sender("Von: Max <max@firma.example>") == "max@firma.example"
    assert forwarded_original_sender("no header") is None


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Please find the invoice for your order and the packing list", "en"),
        ("يرجى إرسال الفاتورة", "ar"),
        ("कृपया चालान भेजें", "hi"),
        ("请尽快付款谢谢", "zh"),
        ("Por favor envíe la factura para el pedido con gracias", "es"),
        ("Bitte senden Sie die Rechnung und danke für die Bestellung", "de"),
        ("bhai payment kab hai, kya aap bhej doge", "hi-Latn"),
        ("12345", None),
    ],
)
def test_detect_language(text: str, lang: str | None) -> None:
    assert detect_language(text) == lang


def test_html_to_text_strips_scripts_and_keeps_blocks() -> None:
    html = "<html><head><style>p{}</style></head><body><p>Hello&nbsp;there</p><table><tr><td>A</td><td>B</td></tr></table><script>alert(1)</script></body></html>"
    assert html_to_text(html) == "Hello there\n\nA B"


def test_preview_cuts_at_a_word() -> None:
    assert preview("one two three", 7) == "one…"
    assert preview("  short   text ") == "short text"
