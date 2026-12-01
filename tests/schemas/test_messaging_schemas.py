"""Request shapes of messages, templates and the inbox by hand (ADRs 0096, 0097)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.approval_constants import ActionType
from app.schemas.approval import PersonSendCreate, Reasoning
from app.schemas.messaging import (
    MessageCreate,
    MessageTemplateCreate,
    ReplyCreate,
    ThreadUpdate,
)


def message(**kw: Any) -> dict[str, Any]:
    return {
        "subject_type": "shipment",
        "subject_id": str(uuid.uuid4()),
        "channel": "email",
        "party_id": str(uuid.uuid4()),
        "contact_ids": [str(uuid.uuid4())],
        "body": "Hello",
        **kw,
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"to": ["x@y.example"]},
        {"email": "x@y.example"},
        {"contact_ids": []},
        {"body": None},
        {"body": ""},
        {"subject_type": "spaceship"},
        {"channel": "sms"},
        {"send_at": "2026-12-01T10:00:00"},
    ],
)
def test_message_create_refusals(extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        MessageCreate.model_validate(message(**extra))


def test_message_create_needs_distinct_contacts_and_documents() -> None:
    c, d = str(uuid.uuid4()), str(uuid.uuid4())
    with pytest.raises(ValidationError):
        MessageCreate.model_validate(message(contact_ids=[c, c]))
    with pytest.raises(ValidationError):
        MessageCreate.model_validate(message(document_ids=[d, d]))
    ok = MessageCreate.model_validate(message(body=None, template_id=str(uuid.uuid4())))
    assert ok.body is None


def template(**kw: Any) -> dict[str, Any]:
    return {"name": "Cover", "body_template": "Hi", **kw}


@pytest.mark.parametrize(
    "extra",
    [
        {"channel": "whatsapp", "subject_template": "S"},
        {"whatsapp_template_name": "x", "whatsapp_language": "en"},
        {"channel": "whatsapp", "whatsapp_template_name": "x"},
        {"channel": "whatsapp", "whatsapp_template_name": "Bad Name", "whatsapp_language": "en"},
        {"whatsapp_parameters": ["shipment.ref"]},
        {"locale": "english"},
        {"name": ""},
    ],
)
def test_template_create_refusals(extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        MessageTemplateCreate.model_validate(template(**extra))


def test_thread_update_needs_a_change_and_booleans() -> None:
    with pytest.raises(ValidationError):
        ThreadUpdate.model_validate({})
    with pytest.raises(ValidationError):
        ThreadUpdate.model_validate({"read": None})
    assert ThreadUpdate.model_validate({"assigned_to": None}).model_fields_set == {"assigned_to"}


def test_reply_needs_text_or_a_template() -> None:
    with pytest.raises(ValidationError):
        ReplyCreate.model_validate({})
    assert ReplyCreate.model_validate({"body": "Thanks"}).contact_ids == []


def person_send(**kw: Any) -> dict[str, Any]:
    return {
        "action_type": ActionType.SEND_MESSAGE,
        "summary": "Email to Rhein",
        "channel": "email",
        "recipient_party_id": str(uuid.uuid4()),
        "recipient_contact_ids": [str(uuid.uuid4())],
        "payload": {"subject": "S", "body": "B", "attachments": []},
        "reasoning": Reasoning(trigger="t", reasoning="r", if_approved="i").model_dump(),
        **kw,
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"action_type": ActionType.FINALIZE_DOCUMENT},
        {"channel": "phone"},
        {"payload": {"body": "B", "to": "x@y.example"}},
        {"payload": {"body": "B", "whatsapp_template": {"name": "Bad Name", "language": "en"}}},
        {"payload": {"body": "B", "in_thread": {"connection_id": "nope"}}},
        {"payload": {"subject": "S"}},
        {"recipient_contact_ids": []},
    ],
)
def test_person_send_refusals(extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PersonSendCreate.model_validate(person_send(**extra))


def test_person_send_carries_template_and_thread_hints() -> None:
    data = PersonSendCreate.model_validate(
        person_send(
            payload={
                "body": "B",
                "whatsapp_template": {"name": "shipment_booked", "language": "en_US"},
                "in_thread": {"external_thread_id": "18c1"},
            }
        )
    )
    assert data.payload["whatsapp_template"] == {"name": "shipment_booked", "language": "en_US"}
