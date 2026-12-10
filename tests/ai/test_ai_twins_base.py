"""AI twins base (#179), hermetic: the `compliance_assist` switch and its copy, the suggestion
statuses (no "clear" or "final"), the service's refusals before any database work, the applier
registry, and the title phrases of the twins' document types."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.extraction.doc_type import detect_type
from app.core import copy
from app.core.ai_features import SETTING_KEYS, SHADOW_FEATURES, AIFeature
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.exceptions import UnprocessableError
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.ai_suggestion import AISuggestionStatus
from app.schemas.ai_suggestion import (
    AISuggestionCreate,
    AISuggestionDismiss,
    AISuggestionRead,
    EvidenceItem,
)
from app.services import ai_suggestion_service as svc


def test_compliance_assist_is_a_switch_with_copy() -> None:
    assert AIFeature.COMPLIANCE_ASSIST.value == "compliance_assist"
    assert "compliance_assist" in SETTING_KEYS
    for table in (copy.AI_FEATURE_NAMES, copy.AI_FEATURE_DESCRIPTIONS, copy.AI_FEATURE_MANUAL):
        assert table["compliance_assist"].strip()
        assert "agent" not in table["compliance_assist"].lower()
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.ai_switches.features[AIFeature.COMPLIANCE_ASSIST] is True
    # Joins shadow with its first twin's ShadowJob (ADR 0080 amendment, #179).
    assert AIFeature.COMPLIANCE_ASSIST not in SHADOW_FEATURES


def test_compliance_assist_reads_its_environment_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_COMPLIANCE_ASSIST_ENABLED", "false")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.ai_switches.features[AIFeature.COMPLIANCE_ASSIST] is False


def test_no_status_means_clear_or_final() -> None:
    values = {s.value for s in AISuggestionStatus}
    assert values == {"open", "accepted", "dismissed", "superseded"}
    assert not values & {"clear", "cleared", "final", "approved", "resolved", "confirmed"}
    assert set(copy.AI_SUGGESTION_STATUS_LABELS) == values
    schema = AISuggestionRead.model_json_schema()
    assert set(schema["$defs"]["AISuggestionStatus"]["enum"]) == values
    assert not [f for f in schema["properties"] if "clear" in f or "final" in f]


def _service() -> svc.AISuggestionService:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    suggestions = MagicMock()
    suggestions.supersede_open = AsyncMock(side_effect=AssertionError("no database work"))
    return svc.AISuggestionService(
        ctx, MagicMock(), suggestions=suggestions, audit=MagicMock(), events=MagicMock()
    )


def _create(**kw: Any) -> AISuggestionCreate:
    data: dict[str, Any] = {
        "subject_type": "party",
        "subject_id": uuid.uuid4(),
        "suggested_value": "0904.11",
        "evidence": [{"source_id": "doc-1", "quote": "pepper"}],
        "confidence": Decimal("0.8"),
        "job": "export_control_suggest",
    }
    data.update(kw)
    return AISuggestionCreate.model_validate(data)


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"evidence": []}, "ai_suggestion_evidence_required"),
        ({"evidence": [{}]}, "ai_suggestion_evidence_invalid"),
        ({"evidence": [{"quote": "pepper"}]}, "ai_suggestion_evidence_invalid"),
        ({"evidence": [{"source_id": "doc-1"}]}, "ai_suggestion_evidence_invalid"),
        (
            {"evidence": [{"source_id": "d", "quote": "q", "extra": 1}]},
            "ai_suggestion_evidence_invalid",
        ),
        ({"confidence": Decimal("1.0001")}, "ai_suggestion_confidence_invalid"),
        ({"confidence": Decimal("-0.01")}, "ai_suggestion_confidence_invalid"),
        ({"subject_type": "spaceship"}, "ai_suggestion_subject_unknown"),
    ],
)
async def test_the_service_refuses_before_writing(kw: dict[str, Any], code: str) -> None:
    with pytest.raises(UnprocessableError) as caught:
        await _service().create(_create(**kw))
    assert (caught.value.details or {})["code"] == code


def test_dismiss_reason_is_trimmed_and_bounded() -> None:
    assert AISuggestionDismiss(reason="  wrong  ").reason == "wrong"
    assert AISuggestionDismiss().reason is None
    with pytest.raises(ValueError, match="at most 500"):
        AISuggestionDismiss(reason="x" * 501)


def test_applier_registry() -> None:
    async def first(*_: Any, **__: Any) -> None:
        return None

    async def second(*_: Any, **__: Any) -> None:
        return None

    perms = {"decide": Permission.FINANCE_WRITE, "read": Permission.FINANCE_READ}
    svc.register_applier("spaceship", first, **perms)
    try:
        svc.register_applier("spaceship", first, **perms)  # the same registration again is fine
        with pytest.raises(ValueError, match="already registered"):
            svc.register_applier("spaceship", second, **perms)
        with pytest.raises(ValueError, match="already registered"):
            svc.register_applier(
                "spaceship", first, decide=Permission.TRADE_WRITE, read=Permission.TRADE_READ
            )
        assert svc.appliers()["spaceship"] is first
        assert svc.rule_for("spaceship").decide is Permission.FINANCE_WRITE
        assert "spaceship" in svc.readable_subject_types(frozenset({Permission.FINANCE_READ}))
        assert "spaceship" not in svc.readable_subject_types(frozenset({Permission.TRADE_READ}))
    finally:
        svc.unregister_applier("spaceship")
    assert "spaceship" not in svc.appliers()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("PRODUCT SPECIFICATION", "SPEC"),
        ("FX DEAL CONFIRMATION", "DEAL_CONFIRMATION"),
        ("BANK GUARANTEE NO. 77", "GUARANTEE"),
        ("NOTICE OF REFUSAL", "BANK_DISCREPANCY"),
        ("CREDIT LIMIT DECISION", "INSURER_LIMIT"),
        ("CERTIFICATE OF ANALYSIS", "COA"),
    ],
)
def test_title_phrases_of_the_twins_types(title: str, expected: str) -> None:
    assert detect_type(["Synthetic Bank Ltd", title]).best == expected


def test_new_types_have_display_names() -> None:
    for code in ("SPEC", "PRODUCT_CERT", "KYC_ID", "SUPPLIER_BILL", "VENDOR_BILL", "BOE_IN"):
        assert copy.DOCUMENT_TYPES[code]


def test_unregistered_subject_types_use_the_subject_registry_else_trade() -> None:
    invoice = svc.rule_for("invoice")
    assert (invoice.decide, invoice.read) == (Permission.FINANCE_WRITE, Permission.FINANCE_READ)
    party = svc.rule_for("party")
    assert (party.decide, party.read) == (Permission.MASTER_WRITE, Permission.MASTER_READ)
    other = svc.rule_for("not_a_subject")
    assert (other.decide, other.read) == (Permission.TRADE_WRITE, Permission.TRADE_READ)
    assert "invoice" not in svc.readable_subject_types(frozenset({Permission.TRADE_READ}))


def test_evidence_item_needs_a_source_and_a_quote_or_locator() -> None:
    item = EvidenceItem(source_id="doc-1", locator={"page": 2})
    assert item.quote is None
    with pytest.raises(ValueError, match="quote or a locator"):
        EvidenceItem(source_id="doc-1", locator={})
