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
