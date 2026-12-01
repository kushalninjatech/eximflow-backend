"""Memory and skills, pure parts: duplicates, contradictions, scope rules, content hashes."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.exceptions import BadRequestError
from app.models.memory import MemoryItem
from app.schemas.memory import MemoryProposal, MemoryScopeRef
from app.schemas.skill import SkillVersionCreate
from app.services.memory_service import (
    contradicts,
    decimal_confidence,
    normalise,
    same_fact,
    scope_ref,
)
from app.services.skill_service import content_hash, validate_version

PARTY = uuid.uuid4()


def item(
    text: str, *, field: str | None = None, value: str | None = None, **kw: object
) -> MemoryItem:
    structured = {"field": field, "value": value} if field else {}
    base: dict[str, object] = {
        "scope": "party",
        "scope_id": PARTY,
        "scope_key": None,
        "kind": "preference",
        "text": text,
        "structured": structured,
    }
    base.update(kw)
    return MemoryItem(**base)


def test_normalise_folds_case_and_punctuation() -> None:
    assert normalise("One combined PDF, please!") == normalise("one combined pdf please")


def test_duplicates_need_same_scope_and_kind() -> None:
    a = item("Wants one combined PDF")
    assert same_fact(a, item("wants one COMBINED pdf."))
    assert not same_fact(a, item("Wants one combined PDF", kind="fact"))
    assert not same_fact(a, item("Wants one combined PDF", scope_id=uuid.uuid4()))


def test_structured_same_value_is_a_duplicate_different_value_a_contradiction() -> None:
    a = item("Notify party: Shah", field="notify", value="Shah")
    b = item("Use Shah as notify", field="notify", value="Shah")
    c = item("Notify party: Coastal", field="notify", value="Coastal")
    assert same_fact(a, b)
    assert not contradicts(a, b)
    assert contradicts(a, c)
    assert not same_fact(a, c)
    assert not contradicts(a, item("unrelated"))


def test_scope_refs() -> None:
    assert scope_ref("tenant", None, None) == "tenant"
    assert scope_ref("lane", None, "INNSA-DEHAM") == "INNSA-DEHAM"
    assert scope_ref("party", PARTY, None) == str(PARTY)


@pytest.mark.parametrize(("count", "expected"), [(3, "0.6"), (4, "0.7"), (9, "0.8")])
def test_confidence_grows_with_repetition(count: int, expected: str) -> None:
    assert decimal_confidence(count) == Decimal(expected)


@pytest.mark.parametrize(
    "payload",
    [
        {"scope": "party"},
        {"scope": "tenant", "scope_id": str(uuid.uuid4())},
        {"scope": "lane"},
        {"scope": "party", "scope_id": str(uuid.uuid4()), "scope_key": "INNSA-DEHAM"},
    ],
)
def test_scope_shape_is_enforced(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        MemoryScopeRef.model_validate(payload)


def test_a_proposal_needs_provenance() -> None:
    with pytest.raises(ValidationError):
        MemoryProposal.model_validate(
            {
                "scope": "tenant",
                "kind": "fact",
                "text": "hello world",
                "source": "manual",
                "provenance": [],
            }
        )


def version(**kw: object) -> SkillVersionCreate:
    base: dict[str, object] = {
        "prompt_template": "Answer cut-off questions briefly.",
        "tool_allowlist": ["list_cutoffs", "get_shipment"],
        "eval_suite_id": "purser.core.v1",
    }
    base.update(kw)
    return SkillVersionCreate.model_validate(base)


def test_content_hash_ignores_allowlist_order_but_not_content() -> None:
    a = content_hash(version())
    assert a == content_hash(version(tool_allowlist=["get_shipment", "list_cutoffs"]))
    assert a != content_hash(version(prompt_template="Answer cut-off questions at length."))


def test_unknown_tools_and_suites_are_refused() -> None:
    with pytest.raises(BadRequestError):
        validate_version(version(tool_allowlist=["send_payment"]))
    with pytest.raises(BadRequestError):
        validate_version(version(eval_suite_id="nope.v1"))
    validate_version(version())
