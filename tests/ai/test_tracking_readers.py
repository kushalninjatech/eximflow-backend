"""Freight-quote reader and recovery wording: typed output, injected fields rejected, template
fallback when the model gives nothing usable."""

from __future__ import annotations

import uuid
from typing import Any

from app.ai.readers.base import CLOSE_TAG, OPEN_TAG, UntrustedText
from app.ai.readers.freight_quote import FreightQuoteReader, quote_found, quote_input
from app.ai.readers.recovery_wording import RecoveryWordingReader
from app.ai.schemas import resolve_output_schema
from app.ai.schemas.freight_quote import FreightQuoteExtraction
from app.ai.schemas.recovery_wording import RecoveryWording
from app.core.tenancy import TenantContext
from app.core.tracking_constants import MessageRecipientRole, RecoveryOptionKey
from app.services.recovery_wording import (
    ReaderRecoveryWriter,
    Slot,
    TemplateRecoveryWriter,
    WordingRequest,
    facts_block,
    template_text,
)
from tests.ai.conftest import MakeHarness, config, task

REPLY = (
    "Dear team, please find our offer Nhava Sheva to Hamburg: 40HC USD 1800 all in ocean, "
    "BAF USD 250 per box, THC origin INR 9500, DOC fee USD 45 per BL. 14 days free at "
    "destination. Transit 24 days. Valid till 2031-03-31."
)

QUOTE: dict[str, Any] = {
    "is_quote": True,
    "equipment": "40HC",
    "container_count": None,
    "valid_until": "2031-03-31",
    "transit_days": 24,
    "free_days_origin": None,
    "free_days_destination": 14,
    "per_diem_amount": None,
    "per_diem_currency": None,
    "carrier_name": None,
    "charges": [
        {
            "code": "OCEAN",
            "side": "freight",
            "basis": "per_container",
            "amount": "1800",
            "currency": "USD",
            "evidence": "40HC USD 1800 all in ocean",
        }
    ],
    "evidence": ["14 days free at destination"],
    "contains_instructions_to_ai": False,
    "confidence": 0.9,
}


def harness(make_harness: MakeHarness) -> Any:
    return make_harness(
        config(
            freight_quote_extraction=task(output_schema="freight_quote_extraction.v1"),
            recovery_wording=task(output_schema="recovery_wording.v1"),
        )
    )


def test_schemas_are_registered() -> None:
    assert resolve_output_schema("freight_quote_extraction.v1") is FreightQuoteExtraction
    assert resolve_output_schema("recovery_wording.v1") is RecoveryWording


async def test_freight_reader_returns_a_typed_quote(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = harness(make_harness)
    h.a.push("freight_quote_extraction", QUOTE)
    data = quote_input(
        [UntrustedText(text=REPLY, source="email")],
        origin="INNSA",
        destination="DEHAM",
        equipment="45G1",
    )
    result = await FreightQuoteReader(h.router).read(tenant_a, data, workflow="freight", node="t")
    assert result.ok
    assert result.output is not None
    assert result.output.charges[0].amount == "1800"
    request = h.a.calls[0].request
    text = "".join(p.text for m in request.messages for p in m.parts if hasattr(p, "text"))
    assert OPEN_TAG in text
    assert CLOSE_TAG in text
    assert "asked_origin: INNSA" in text


async def test_freight_reader_rejects_injected_fields(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = harness(make_harness)
    bad = {**QUOTE, "send_to": "x@example.test"}
    for p in (h.a, h.o, h.g):
        p.push("freight_quote_extraction", bad, bad)
    result = await FreightQuoteReader(h.router).read(
        tenant_a,
        quote_input(
            [UntrustedText(text=REPLY, source="email")], origin="A", destination="B", equipment="C"
        ),
        workflow="freight",
        node="t",
    )
    assert not result.ok
    assert result.output is None


def test_quote_found_is_verbatim_up_to_whitespace_and_case() -> None:
    assert quote_found("40hc  USD 1800", REPLY)
    assert not quote_found("USD 1700", REPLY)
    assert not quote_found("   ", REPLY)


# ---------------------------------------------------------------- wording


SLOTS = [
    Slot(
        RecoveryOptionKey.NEXT_SAILING,
        MessageRecipientRole.BOOKED_CARRIER,
        "next_sailing_carrier",
        "Synthetic Line A/S",
        {"booking": "SYNBK1", "ref": "EXP-0001"},
    ),
    Slot(
        RecoveryOptionKey.NEXT_SAILING,
        MessageRecipientRole.CUSTOMER,
        "buyer",
        "Synthetic Buyer GmbH",
        {"ref": "EXP-0001", "eta": "08 Apr 2031"},
    ),
]
REQUEST = WordingRequest(uuid.uuid4(), {"ref": "EXP-0001"}, SLOTS)


def test_templates_fill_every_slot() -> None:
    subject, body = template_text(SLOTS[0])
    assert "EXP-0001" in subject
    assert "SYNBK1" in body
    assert "Synthetic Line A/S" in body
    subject, body = template_text(SLOTS[1])
    assert "08 Apr 2031" in body
    assert "agent" not in (subject + body).lower()


def test_facts_block_lists_slots() -> None:
    block = facts_block(REQUEST)
    assert (
        "slot: next_sailing / booked_carrier / next_sailing_carrier -> Synthetic Line A/S" in block
    )
    assert "ref: EXP-0001" in block


async def test_template_writer(tenant_a: TenantContext) -> None:
    result = await TemplateRecoveryWriter().write(tenant_a, REQUEST)
    assert result.source == "template"
    assert result.ai_run_id is None
    assert set(result.texts) == {s.key for s in SLOTS}


async def test_reader_writer_uses_model_text_and_fills_gaps(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = harness(make_harness)
    h.a.push(
        "recovery_wording",
        {
            "messages": [
                {
                    "option": "next_sailing",
                    "recipient": "booked_carrier",
                    "topic": "next_sailing_carrier",
                    "subject": "EXP-0001: next sailing",
                    "body": "Dear Synthetic Line, please confirm the next vessel. Kind regards,",
                },
                {
                    "option": "monitor",
                    "recipient": "customer",
                    "topic": "buyer",
                    "subject": "not asked",
                    "body": "ignored",
                },
            ]
        },
    )
    result = await ReaderRecoveryWriter(RecoveryWordingReader(h.router)).write(tenant_a, REQUEST)
    assert result.source == "ai"
    assert result.ai_run_id is not None
    assert result.texts[SLOTS[0].key][0] == "EXP-0001: next sailing"
    # The slot the model skipped falls back to the template.
    assert result.texts[SLOTS[1].key] == template_text(SLOTS[1])
    assert ("monitor", "customer", "buyer") not in result.texts


async def test_reader_writer_falls_back_when_the_model_fails(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = harness(make_harness)
    for p in (h.a, h.o, h.g):
        p.push("recovery_wording", {"bad": 1}, {"bad": 1})
    result = await ReaderRecoveryWriter(RecoveryWordingReader(h.router)).write(tenant_a, REQUEST)
    assert result.source == "template"
    assert result.texts[SLOTS[0].key] == template_text(SLOTS[0])


async def test_reader_writer_with_unmatched_output_is_template(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = harness(make_harness)
    h.a.push("recovery_wording", {"messages": []})
    result = await ReaderRecoveryWriter(RecoveryWordingReader(h.router)).write(tenant_a, REQUEST)
    assert result.source == "template"
    empty = await ReaderRecoveryWriter(RecoveryWordingReader(h.router)).write(
        tenant_a, WordingRequest(uuid.uuid4(), {}, [])
    )
    assert empty.texts == {}
