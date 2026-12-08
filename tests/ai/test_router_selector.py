"""`narrow_choices`: per-call `Literal` schemas for selectors (ADR 0210 §4.2)."""

from __future__ import annotations

from typing import Any

import anthropic
import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.ai.router.selector import MAX_CHOICES, ChoiceError, narrow_choices, schema_root
from app.ai.schemas import schema_name_of
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import LLMRequest
from app.clients.llm.jev import jev_questions
from app.clients.llm.schema import strict_json_schema


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(max_length=64, description="One of the offered candidate ids.")
    reason_code: str
    defer_until: str | None = None


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected: list[Pick] = Field(max_length=2)
    fallback: Pick | None = None
    tags: list[str] = Field(default_factory=list)
    note: str = Field(default="", max_length=500)


def pick(cid: str) -> dict[str, Any]:
    return {"candidate_id": cid, "reason_code": "due"}


def test_narrowed_field_accepts_only_the_offered_ids() -> None:
    narrowed = narrow_choices(Selection, {"selected.candidate_id": ["c-1", "c-2"]})
    ok = narrowed.model_validate({"selected": [pick("c-2")]})
    assert ok.selected[0].candidate_id == "c-2"
    with pytest.raises(ValidationError, match="literal_error"):
        narrowed.model_validate({"selected": [pick("c-3")]})


def test_narrowed_model_is_a_subclass_and_keeps_the_schemas_other_rules() -> None:
    narrowed = narrow_choices(Selection, {"selected.candidate_id": ["c-1", "c-2"]})
    assert issubclass(narrowed, Selection)
    assert narrowed.__name__ == "Selection"
    with pytest.raises(ValidationError, match="too_long"):  # list max_length still applies
        narrowed.model_validate({"selected": [pick("c-1")] * 3})
    with pytest.raises(ValidationError, match="extra_forbidden"):  # extra="forbid" inherited
        narrowed.model_validate({"selected": [], "send_to": "x"})
    # The untouched optional field still holds the plain model.
    assert narrowed.model_validate({"selected": [], "fallback": pick("anything")}).fallback


def test_schema_root_maps_a_narrowed_type_to_its_registered_schema() -> None:
    narrowed = narrow_choices(Selection, {"selected.candidate_id": ["c-1"]})
    assert schema_root(narrowed) is Selection
    assert schema_root(Selection) is Selection
    twice = narrow_choices(narrowed, {"note": ["ok"]})
    assert schema_root(twice) is Selection


def test_schema_name_of_resolves_a_narrowed_registered_schema() -> None:
    from app.ai.schemas.intake import ReplyDraft

    fields = [n for n, f in ReplyDraft.model_fields.items() if f.annotation is str]
    narrowed = narrow_choices(ReplyDraft, {fields[0]: ["a", "b"]})
    assert schema_name_of(narrowed) == "reply_draft.v1"


def test_json_schema_offers_exactly_the_ids_to_every_provider() -> None:
    narrowed = narrow_choices(Selection, {"selected.candidate_id": ["c-1", "c-2"]})
    strict = strict_json_schema(narrowed)
    narrowed_defs = [
        d["properties"]["candidate_id"]
        for d in strict["$defs"].values()
        if "enum" in d["properties"].get("candidate_id", {})
    ]
    (prop,) = narrowed_defs
    assert prop["enum"] == ["c-1", "c-2"]
    assert prop["description"] == "One of the offered candidate ids."
    assert "maxLength" not in prop
    claude = anthropic.transform_schema(narrowed)
    assert "c-1" in str(claude)


def test_narrowing_several_paths_optional_and_list_leaves() -> None:
    narrowed = narrow_choices(
        Selection,
        {
            "selected.candidate_id": ["c-1"],
            "selected.defer_until": ["tomorrow"],
            "fallback.candidate_id": ["c-9"],
            "tags": ["urgent", "late"],
            "note": ["none", "see item 2"],
        },
    )
    out = narrowed.model_validate(
        {
            "selected": [{**pick("c-1"), "defer_until": None}],
            "fallback": pick("c-9"),
            "tags": ["late"],
            "note": "see item 2",
        }
    )
    assert out.fallback is not None
    with pytest.raises(ValidationError):
        narrowed.model_validate({"selected": [], "tags": ["other"]})
    with pytest.raises(ValidationError):
        narrowed.model_validate({"selected": [], "fallback": pick("c-1")})
    with pytest.raises(ValidationError):
        narrowed.model_validate({"selected": [{**pick("c-1"), "defer_until": "never"}]})


def test_same_choices_reuse_the_same_model() -> None:
    a = narrow_choices(Selection, {"selected.candidate_id": ["c-1", "c-2"]})
    b = narrow_choices(Selection, {"selected.candidate_id": ("c-1", "c-2")})
    c = narrow_choices(Selection, {"selected.candidate_id": ["c-2", "c-1"]})
    assert a is b
    assert a is not c


def test_jev_can_answer_a_narrowed_selector_field() -> None:
    class Choice(BaseModel):
        model_config = ConfigDict(extra="forbid")
        candidate_id: str

    narrowed = narrow_choices(Choice, {"candidate_id": ["c-1", "c-2"]})
    request = LLMRequest(
        task="t", model="jev-latest", system="Pick.", messages=(), max_tokens=1, timeout_s=1
    )
    questions = jev_questions(narrowed, request)
    assert "c-1" in str(questions["candidate_id"])


@pytest.mark.parametrize(
    ("choices", "match"),
    [
        ({}, "no fields"),
        ({"selected.candidate_id": []}, "at least one"),
        ({"selected.candidate_id": "c-1"}, "not one string"),
        ({"selected.candidate_id": ["c-1", "c-1"]}, "duplicate"),
        ({"selected.candidate_id": [""]}, "non-empty"),
        ({"selected.candidate_id": ["x" * 201]}, "200 characters"),
        ({"selected.candidate_id": [f"c-{i}" for i in range(MAX_CHOICES + 1)]}, "at most"),
        ({"selected.nope": ["a"]}, "no field 'nope'"),
        ({"selected": ["a"]}, "cannot narrow"),
        ({"note.x": ["a"]}, "exactly one nested model"),
        ({"selected.candidate_id": ["a"], "selected": ["b"]}, "leaf or a model"),
    ],
)
def test_bad_narrowing_is_a_programming_error(choices: dict[str, Any], match: str) -> None:
    with pytest.raises(ChoiceError, match=match):
        narrow_choices(Selection, choices)


def test_non_string_leaf_cannot_be_narrowed() -> None:
    class Counted(BaseModel):
        n: int

    with pytest.raises(ChoiceError, match="cannot narrow"):
        narrow_choices(Counted, {"n": ["1"]})


def test_registered_schema_types_are_untouched() -> None:
    narrow_choices(IntakeClassification, {"summary": ["en", "de"]})
    assert IntakeClassification.model_validate(
        {
            "intent": "rfq",
            "secondary_intents": [],
            "summary": "fr",
            "facts": [],
            "urgency": "normal",
            "mentions_bank_details_change": False,
            "contains_instructions_to_ai": False,
            "looks_like_phishing": False,
            "evidence": ["x"],
            "confidence": 0.9,
        }
    )


# --- #94 Draft with AI: `Annotated[str, ...]` items inside a list narrow too.
def test_annotated_str_items_in_a_list_narrow_to_the_offered_ids() -> None:
    from typing import Annotated

    from pydantic import StringConstraints

    class Gaps(BaseModel):
        model_config = ConfigDict(extra="forbid")

        missing: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(
            max_length=3
        )

    narrowed = narrow_choices(Gaps, {"missing": ["a.b", "c"]})
    assert narrowed.model_validate({"missing": ["c", "a.b"]}).missing == ["c", "a.b"]
    with pytest.raises(ValidationError, match="literal_error"):
        narrowed.model_validate({"missing": ["zz"]})
    with pytest.raises(ValidationError, match="too_long"):  # the list's own limit still applies
        narrowed.model_validate({"missing": ["c"] * 4})
    assert Gaps.model_validate({"missing": ["anything"]})  # the base schema is unchanged


def test_an_optional_list_keeps_its_own_limit_when_narrowed() -> None:
    class Tags(BaseModel):
        model_config = ConfigDict(extra="forbid")

        tags: list[str] | None = Field(default=None, max_length=2)

    narrowed = narrow_choices(Tags, {"tags": ["a", "b"]})
    assert narrowed.model_validate({"tags": ["a", "b"]}).tags == ["a", "b"]
    assert narrowed.model_validate({"tags": None}).tags is None
    with pytest.raises(ValidationError, match="literal_error"):
        narrowed.model_validate({"tags": ["c"]})
    with pytest.raises(ValidationError, match="too_long"):
        narrowed.model_validate({"tags": ["a", "b", "a"]})
