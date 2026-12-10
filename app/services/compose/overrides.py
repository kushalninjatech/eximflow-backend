"""Changing the data behind a generated document by hand (DOC-04; ADR 0095). Pure functions.

The data is the document's `ComposeContext` as JSON. A person's changes are a map of dotted paths
(`master.lines.0.marks`, `master.payment_terms`, `doc_date`) to JSON values, applied over what
master data said. Rules:

- a path must already exist in the data (a field set to null counts; an index past the end of a
  list does not): nothing is invented;
- some values are never changed here, because they come from somewhere a person must change on
  purpose: the document's identity and number, our own company and bank details (a changed account
  on an invoice is how payment fraud works), the LC terms, every amount and the currency (fix the
  order or the shipment, so every document agrees), and any record id;
- the result must still be a valid context (types, units, lengths), checked by the model itself.

Values a person changes that other documents also print (consignee, quantities...) are not
refused: the document check compares the rendered document with master data, and a mismatch is a
finding a person must resolve or accept before the document can be finalised.
"""

from __future__ import annotations

import copy as _copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.services.compose.context import ComposeContext

PATH = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z0-9_]+)*$")
MAX_OVERRIDES = 200

# Prefixes (whole path segments) that are never changed through the data editor.
DENIED_PREFIXES: tuple[str, ...] = (
    "doc_type",
    "doc_number",
    "master.subject",
    "master.trade_direction",
    "master.seller",
    "master.letterhead_lines",
    "master.bank",
    "master.signatory",
    "master.lc",
    "master.currency",
    "master.totals",
    "master.pi_number",
    # --- #311 buyer variant: wording and layout come from the variant, not from the editor
    "layout",
    "buyer_wording",
    "buyer_variant",
    # Statutory declarations come from the country pack and the company's registrations (fix
    # the registration instead); a certificate or advice quotes the invoice as it is (ADR 0124).
    "master.declarations",
    "master.invoice_number",
    "master.invoice_date",
    # A certificate of analysis prints the quality check's results and verdict: fix the check.
    "master.analysis.rows",
    "master.analysis.outcome",
    "master.analysis.concession",
    "master.analysis.inspection_ref",
)
# Last segments that are never changed, wherever they appear.
# `clause`: the letter of credit's own words a certificate statement answers.
DENIED_LEAVES = frozenset({"id", "unit_price", "amount", "discount", "membership_id", "clause"})


class OverrideError(ValueError):
    """`code`: `override_path` (not allowed), `override_unknown` (not in the data) or
    `override_invalid` (the result doesn't validate); `paths` lists the offending ones."""

    def __init__(self, code: str, paths: list[str]) -> None:
        super().__init__(f"{code}: {', '.join(paths)}")
        self.code = code
        self.paths = paths


@dataclass(frozen=True)
class Change:
    path: str
    old: Any
    new: Any


def allowed(path: str) -> bool:
    if not PATH.fullmatch(path):
        return False
    segments = path.split(".")
    if segments[-1] in DENIED_LEAVES:
        return False
    return not any(path == p or path.startswith(p + ".") for p in DENIED_PREFIXES)


def _walk(data: Any, path: str) -> tuple[Any, str | int] | None:
    """(the container holding the path's last segment, that segment) or None if absent."""
    node = data
    segments = path.split(".")
    for i, segment in enumerate(segments):
        last = i == len(segments) - 1
        if isinstance(node, dict):
            if segment not in node:
                return None
            if last:
                return node, segment
            node = node[segment]
        elif isinstance(node, list):
            if not segment.isdigit() or int(segment) >= len(node):
                return None
            if last:
                return node, int(segment)
            node = node[int(segment)]
        else:
            return None
    return None


def value_at(data: Any, path: str) -> Any:
    found = _walk(data, path)
    if found is None:
        raise KeyError(path)
    container, key = found
    return container[key]


def exists(data: Any, path: str) -> bool:
    return _walk(data, path) is not None


def apply(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    """`base` with every override set; raises `OverrideError` for a refused or unknown path."""
    refused = sorted(p for p in overrides if not allowed(p))
    if refused:
        raise OverrideError("override_path", refused)
    out = _copy.deepcopy(dict(base))
    unknown: list[str] = []
    for path in sorted(overrides):
        found = _walk(out, path)
        if found is None:
            unknown.append(path)
            continue
        container, key = found
        container[key] = _copy.deepcopy(overrides[path])
    if unknown:
        raise OverrideError("override_unknown", unknown)
    return out


def validated(data: Mapping[str, Any]) -> ComposeContext:
    """The data as a context; `override_invalid` with the paths pydantic named."""
    try:
        return ComposeContext.model_validate(data)
    except ValidationError as exc:
        paths = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise OverrideError("override_invalid", paths) from None


def carried(
    base: Mapping[str, Any], overrides: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """Overrides that still apply to new master data, and the paths that no longer exist."""
    keep = {p: v for p, v in overrides.items() if allowed(p) and exists(base, p)}
    return keep, sorted(set(overrides) - set(keep))


def changes(before: Mapping[str, Any], after: Mapping[str, Any], paths: set[str]) -> list[Change]:
    """old -> new at each path whose value differs between the two contexts."""
    out: list[Change] = []
    for path in sorted(paths):
        old = value_at(before, path) if exists(before, path) else None
        new = value_at(after, path) if exists(after, path) else None
        if old != new:
            out.append(Change(path, old, new))
    return out


def flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    """Every leaf of the data by path; a list of plain values (address lines) is one leaf."""
    out: dict[str, Any] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            out |= flatten(value, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(data, list) and any(isinstance(v, dict | list) for v in data):
        for i, value in enumerate(data):
            out |= flatten(value, f"{prefix}.{i}" if prefix else str(i))
    else:
        out[prefix] = data
    return out


def diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[Change]:
    """Field-level differences between two versions' data (DOC-08)."""
    old, new = flatten(before), flatten(after)
    return [
        Change(path, old.get(path), new.get(path))
        for path in sorted(set(old) | set(new))
        if old.get(path) != new.get(path)
    ]
