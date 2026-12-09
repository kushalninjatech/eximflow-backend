"""JSON Schema helpers shared by the adapters (vendor-free).

Our output models are plain Pydantic models. Providers' strict JSON modes want every object closed
(`additionalProperties: false`) and every property listed in `required` (optional values are
expressed as nullable). `strict_json_schema` derives that shape from `model_json_schema()`; the
Pydantic model still validates the result, so the schema only steers decoding.
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel

type JsonSchema = dict[str, Any]


def strict_json_schema(output_type: type[BaseModel]) -> JsonSchema:
    schema = copy.deepcopy(output_type.model_json_schema())
    _close(schema)
    return schema


def _close(node: Any) -> None:
    if isinstance(node, dict):
        if node.get("type") == "object" and "properties" in node:
            node["additionalProperties"] = False
            node["required"] = list(node["properties"].keys())
        # `default` is informational for providers and some strict modes reject it.
        node.pop("default", None)
        for value in node.values():
            _close(value)
    elif isinstance(node, list):
        for item in node:
            _close(item)


# --------------------------------------------------------------------------- decoding schemas
# Gemini compiles a response schema into a state machine for constrained decoding and rejects one
# that is too big (HTTP 400 INVALID_ARGUMENT, "too many states for serving", #625). Google's
# structured-output guide (ai.google.dev/gemini-api/docs/structured-output, read 2026-12-09):
# `minItems`/`maxItems` are enforced by repeating the item schema per counted position; long
# enums, `anyOf` branches and numeric bounds all add states; `minLength`/`maxLength` are ignored;
# `pattern` is not listed as supported. Its advice: keep the structure in the schema, move the
# other rules out and validate them in the application. Our Pydantic model is that validation:
# `parse_output` rejects an answer that breaks a dropped bound, and the router's validation retry
# and escalation take it from there.

# Keywords that only bound values; the Pydantic model enforces every one of them.
_BOUND_KEYWORDS = frozenset(
    {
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
        "minProperties",
        "maxProperties",
        "title",
        "default",
    }
)
# An enum with more values than this becomes a hint in the description instead of a decoding
# constraint. Counted before an optional field's `null` is added, so a kept enum has at most 16
# values plus null.
MAX_DECODING_ENUM = 16


def decoding_json_schema(schema: JsonSchema, *, max_enum: int = MAX_DECODING_ENUM) -> JsonSchema:
    """A copy of `schema` that keeps only its structure, for constrained decoders with a size cap.

    Keeps objects, properties, `required`, `additionalProperties`, arrays' `items`, `$defs`/`$ref`,
    types, descriptions and short enums (at most `max_enum` values, plus null when optional). Drops length, count, range and pattern bounds, turns a
    long enum into a description hint and `const` into a one-value enum, and folds the
    `anyOf: [<scalar>, null]` Pydantic emits for optional scalars into `type: [<scalar>, "null"]`.
    The result accepts a superset of what `schema` accepts, so the caller must validate.
    """
    out = _simplify(copy.deepcopy(schema), max_enum)
    assert isinstance(out, dict)
    return out


def _simplify(node: Any, max_enum: int) -> Any:
    if isinstance(node, list):
        return [_simplify(item, max_enum) for item in node]
    if not isinstance(node, dict):
        return node
    out: JsonSchema = {}
    for key, value in node.items():
        # Property and definition names are handled below, so every key here is a keyword.
        if key in _BOUND_KEYWORDS:
            continue
        if key in ("properties", "$defs"):
            out[key] = {name: _simplify(sub, max_enum) for name, sub in value.items()}
        else:
            out[key] = _simplify(value, max_enum)
    if "const" in out:
        out["enum"] = [out.pop("const")]
    enum = out.get("enum")
    if isinstance(enum, list) and len(enum) > max_enum:
        del out["enum"]
        hint = "One of: " + ", ".join(str(v) for v in enum) + "."
        out["description"] = f"{out['description']} {hint}" if out.get("description") else hint
    return _fold_nullable(out)


def _fold_nullable(node: JsonSchema) -> JsonSchema:
    branches = node.get("anyOf")
    if not isinstance(branches, list) or len(branches) != 2:
        return node
    nulls = [b for b in branches if b == {"type": "null"}]
    others = [b for b in branches if b != {"type": "null"}]
    if len(nulls) != 1 or len(others) != 1:
        return node
    scalar = others[0]
    kind = scalar.get("type")
    if not isinstance(kind, str) or kind in ("object", "array", "null") or "$ref" in scalar:
        return node
    folded = {k: v for k, v in node.items() if k != "anyOf"}
    outer, inner = node.get("description"), scalar.get("description")
    folded.update(scalar)
    if outer and inner and outer != inner:
        folded["description"] = f"{outer} {inner}"
    elif outer:
        folded["description"] = outer
    folded["type"] = [kind, "null"]
    if isinstance(folded.get("enum"), list) and None not in folded["enum"]:
        folded["enum"] = [*folded["enum"], None]
    return folded
