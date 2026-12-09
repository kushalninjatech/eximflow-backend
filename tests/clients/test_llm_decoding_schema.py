"""Structure-only response schemas for Gemini's constrained decoding (#625).

Gemini rejected the narrowed `form_draft.v1` and `document_reading.v1` schemas with HTTP 400
"too many states for serving". The Google adapter now sends `decoding_json_schema(...)` (no
bounds, no long enums) and our Pydantic model stays the validator.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.ai.drafts.kinds import KINDS
from app.ai.readers.form_draft import output_type_for
from app.ai.schemas.document_extraction import DocumentReading
from app.clients.llm.schema import MAX_DECODING_ENUM, decoding_json_schema, strict_json_schema
from tests.clients.test_llm_adapters import Capture, gemini_response, google_provider, request

DROPPED = {
    "minItems",
    "maxItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "const",
    "title",
    "default",
}


def keywords(node: Any) -> set[str]:
    """Every JSON Schema keyword used anywhere (property and $defs names excluded)."""
    found: set[str] = set()
    if isinstance(node, list):
        for item in node:
            found |= keywords(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            found.add(key)
            if key in ("properties", "$defs"):
                for sub in value.values():
                    found |= keywords(sub)
            else:
                found |= keywords(value)
    return found


def enums(node: Any) -> list[list[Any]]:
    out: list[list[Any]] = []
    if isinstance(node, list):
        for item in node:
            out += enums(item)
    elif isinstance(node, dict):
        if isinstance(node.get("enum"), list):
            out.append(node["enum"])
        for value in node.values():
            out += enums(value)
    return out


def form_draft_type() -> type[BaseModel]:
    kind = KINDS["quotation"]
    return output_type_for(kind.read_paths(), ["doc:s1"])


# ---------------------------------------------------------------- the simplifier


def test_form_draft_schema_keeps_structure_and_drops_bounds() -> None:
    strict = strict_json_schema(form_draft_type())
    out = decoding_json_schema(strict)
    assert not keywords(out) & DROPPED
    assert all(len(e) <= MAX_DECODING_ENUM for e in enums(out))
    field = out["$defs"]["FormDraftField"]
    assert field["additionalProperties"] is False
    assert field["required"] == ["path", "value", "confidence", "evidence", "reasoning"]
    assert field["properties"]["evidence"] == {
        "items": {"$ref": "#/$defs/DraftEvidence"},
        "type": "array",
    }
    # The long path enum (85 quotation paths) becomes a hint, not a decoding constraint.
    path = field["properties"]["path"]
    assert path["type"] == "string"
    assert "enum" not in path
    assert "lines.19.packing" in path["description"]
    assert path["description"].startswith('Dotted form path, for example "lines.0.quantity".')
    # `const` (the one source ref) becomes a one-value enum; optional scalars fold to a type list.
    evidence = out["$defs"]["DraftEvidence"]["properties"]
    assert evidence["source_ref"]["enum"] == ["doc:s1"]
    assert evidence["page"] == {"type": ["integer", "null"]}
    assert field["properties"]["value"] == {"type": ["string", "null"]}
    assert out["required"] == ["fields", "missing"]
    assert out["properties"]["fields"] == {
        "items": {"$ref": "#/$defs/FormDraftField"},
        "type": "array",
    }


def test_document_reading_schema_keeps_structure_and_drops_bounds() -> None:
    out = decoding_json_schema(strict_json_schema(DocumentReading))
    assert not keywords(out) & DROPPED
    cell = out["$defs"]["FieldReading"]
    assert cell["properties"]["key"] == {
        "description": "A field key from the list in the instructions.",
        "type": "string",
    }
    assert cell["properties"]["page"] == {"type": "integer"}
    row = out["$defs"]["TableRow"]
    assert row["properties"]["table"] == {"enum": ["line", "equipment"], "type": "string"}
    assert row["properties"]["cells"] == {
        "items": {"$ref": "#/$defs/FieldReading"},
        "type": "array",
    }
    assert out["properties"]["rows"] == {"items": {"$ref": "#/$defs/TableRow"}, "type": "array"}


def test_simplifier_does_not_mutate_its_input() -> None:
    strict = strict_json_schema(DocumentReading)
    before = json.dumps(strict, sort_keys=True)
    decoding_json_schema(strict)
    assert json.dumps(strict, sort_keys=True) == before


def test_short_enums_stay_and_long_enums_become_hints() -> None:
    schema = {
        "type": "object",
        "properties": {
            "short": {"type": "string", "enum": ["a", "b"]},
            "long": {"type": "string", "enum": [f"v{i}" for i in range(20)]},
        },
    }
    out = decoding_json_schema(schema, max_enum=5)
    assert out["properties"]["short"]["enum"] == ["a", "b"]
    assert "enum" not in out["properties"]["long"]
    assert out["properties"]["long"]["description"].startswith("One of: v0, v1,")


def test_nullable_enum_and_ref_branches() -> None:
    class Inner(BaseModel):
        x: int

    class M(BaseModel):
        model_config = ConfigDict(extra="forbid")

        mode: Literal["a", "b"] | None
        inner: Inner | None
        items: list[str] | None

    out = decoding_json_schema(strict_json_schema(M))
    props = out["properties"]
    assert props["mode"] == {"enum": ["a", "b", None], "type": ["string", "null"]}
    # A model or a list stays an anyOf: folding only applies to scalars.
    assert {"type": "null"} in props["inner"]["anyOf"]
    assert {"type": "null"} in props["items"]["anyOf"]


def test_properties_named_like_keywords_are_kept() -> None:
    class M(BaseModel):
        title: str
        pattern: str = Field(max_length=3)

    out = decoding_json_schema(strict_json_schema(M))
    assert set(out["properties"]) == {"title", "pattern"}
    assert out["required"] == ["title", "pattern"]
    assert out["properties"]["pattern"] == {"type": "string"}


# ---------------------------------------------------------------- the Google adapter


class Capped(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tags: list[str] = Field(max_length=2)
    score: float = Field(ge=0, le=1)


async def test_google_sends_the_structure_only_schema() -> None:
    cap = Capture()

    def handler(req: httpx.Request) -> httpx.Response:
        cap.take(req)
        return httpx.Response(200, json=gemini_response('{"tags": ["a"], "score": 0.5}'))

    resp = await google_provider(handler).complete_structured(request("gemini-x"), Capped)
    sent = cap.bodies[0]["generationConfig"]["responseJsonSchema"]
    assert sent == decoding_json_schema(strict_json_schema(Capped))
    assert sent["properties"]["tags"] == {"items": {"type": "string"}, "type": "array"}
    assert sent["properties"]["score"] == {"type": "number"}
    assert resp.parsed is not None


async def test_google_answer_breaking_a_dropped_bound_fails_validation() -> None:
    too_many = '{"tags": ["a", "b", "c"], "score": 0.5}'
    provider = google_provider(lambda r: httpx.Response(200, json=gemini_response(too_many)))
    resp = await provider.complete_structured(request("gemini-x"), Capped)
    assert resp.parsed is None
    assert resp.validation_error is not None
    assert "tags" in resp.validation_error
    assert resp.raw_text == too_many


async def test_google_form_draft_over_its_evidence_cap_fails_validation() -> None:
    evidence = [{"source_ref": "doc:s1", "page": 1, "quote": "USD"}] * 6  # max 5
    answer = {
        "fields": [
            {
                "path": "currency",
                "value": "USD",
                "confidence": 0.9,
                "evidence": evidence,
                "reasoning": None,
            }
        ],
        "missing": [],
    }
    body = gemini_response(json.dumps(answer))
    provider = google_provider(lambda r: httpx.Response(200, json=body))
    resp = await provider.complete_structured(request("gemini-x"), form_draft_type())
    assert resp.parsed is None
    assert resp.validation_error is not None
    assert "evidence" in resp.validation_error


def test_folding_a_nullable_scalar_keeps_both_descriptions() -> None:
    schema = {
        "type": "object",
        "properties": {
            "both": {
                "description": "Outer.",
                "anyOf": [{"type": "string", "description": "Inner."}, {"type": "null"}],
            },
            "outer": {"description": "Outer.", "anyOf": [{"type": "string"}, {"type": "null"}]},
            "inner": {"anyOf": [{"type": "string", "description": "Inner."}, {"type": "null"}]},
        },
    }
    props = decoding_json_schema(schema)["properties"]
    assert props["both"] == {"description": "Outer. Inner.", "type": ["string", "null"]}
    assert props["outer"] == {"description": "Outer.", "type": ["string", "null"]}
    assert props["inner"] == {"description": "Inner.", "type": ["string", "null"]}


def test_a_kept_enum_has_at_most_max_values_plus_null() -> None:
    values = [f"v{i}" for i in range(MAX_DECODING_ENUM)]
    schema = {"anyOf": [{"type": "string", "enum": values}, {"type": "null"}]}
    out = decoding_json_schema(schema)
    assert out["enum"] == [*values, None]
    assert len(out["enum"]) == MAX_DECODING_ENUM + 1
