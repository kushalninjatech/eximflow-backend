"""Field-level changes for audit entries: {"field": {"from": old, "to": new}}."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

# Never copied into audit changes, whatever the module (hard rule: no bodies/bank data in logs).
SENSITIVE_FIELDS = frozenset({"iban", "account_number", "bank_details", "body", "password"})
IGNORED_FIELDS = frozenset({"updated_at", "version", "created_at"})


def changes_between(
    before: Mapping[str, Any], after: Mapping[str, Any], fields: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    keys = set(fields) if fields is not None else set(before) | set(after)
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(keys - IGNORED_FIELDS):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        if key in SENSITIVE_FIELDS:
            out[key] = {"changed": True}
        else:
            out[key] = {"from": old, "to": new}
    return out
