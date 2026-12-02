"""The shipment's field matrix for the document check (ADR 0033), as the compose service sees it.

Sources: `MASTER` (master data), `BOOKING` (the current booking), the generated document under
its type code (values read back from its rendered HTML, so a template that prints something else
shows up as a discrepancy), and the shipment's other current documents (other generated documents,
and fields people or calibrated auto-accept vouched for on received documents).
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.rules.checks.model import AMOUNT_DUE_FIELD, FieldData, SourceValue
from app.services.compose import formatting as fmt
from app.services.compose.context import (
    ComposeContext,
    equipment,
    goods_total,
    packages_total,
    single_hs,
    weight_totals_kg,
)

type Values = dict[str, FieldData]


@dataclass(frozen=True)
class Source:
    key: str  # MASTER, BOOKING, CI, PL#2 ...
    values: Mapping[str, FieldData]
    document_id: uuid.UUID | None = None
    evidence: Mapping[str, str] = field(default_factory=dict)


def master_values(ctx: ComposeContext) -> Values:
    m = ctx.master
    out: Values = {"consignee.text": "\n".join(m.consignee_lines)}
    if m.notify_lines:
        out["notify.text"] = "\n".join(m.notify_lines)
    net, gross = weight_totals_kg(m.lines)
    if net is not None:
        out["goods.net_weight_kg"] = net
    if gross is not None:
        out["goods.gross_weight_kg"] = gross
    packages = packages_total(m.lines)
    if packages is not None:
        out["goods.packages_count"] = packages
    numbers = [c.number for c in m.containers if c.number]
    if numbers:
        out["container.numbers"] = numbers
    seals = [s for c in m.containers for s in c.seals]
    if seals:
        out["container.seals"] = seals
    kit = equipment(m.containers)
    if kit:
        out["container.equipment"] = kit
    hs = single_hs(m.lines)
    if hs:
        out["goods.hs_code"] = hs
    if m.pol:
        out["transport.pol"] = m.pol
    if m.pod:
        out["transport.pod"] = m.pod
    if m.currency:
        out["invoice.currency"] = m.currency
    total = goods_total(m)
    if total is not None:
        out["invoice.amount"] = total
    return out


def booking_values(ctx: ComposeContext) -> Values:
    b = ctx.master.booking
    if b is None:
        return {}
    out: Values = {}
    if b.vessel_name:
        out["transport.vessel"] = b.vessel_name
    if b.etd is not None:
        out["transport.etd"] = fmt.iso_date(b.etd)
    return out


def document_values(printed: Mapping[str, str], currency: str | None) -> Values:
    """Canonical fields from the values a generated document printed (first occurrences)."""
    out: Values = {}

    def text(src: str, dst: str) -> None:
        if printed.get(src):
            out[dst] = printed[src]

    def number(src: str, dst: str) -> None:
        if printed.get(src):
            try:
                out[dst] = fmt.parse_plain(printed[src])
            except fmt.FormatError:
                return

    for key in (
        "consignee.text",
        "notify.text",
        "transport.pol",
        "transport.pod",
        # A shipment advice prints the vessel and the transport document (ADR 0124).
        "transport.vessel",
        "transport.bl_number",
        "transport.shipped_on_board_date",
    ):
        text(key, key)
    text("goods.description", "goods.description")
    text("lc.number", "lc.number")
    text("invoice.currency", "invoice.currency")
    amount_currency = printed.get("invoice.currency") or currency
    if printed.get("invoice.amount") and amount_currency:
        with contextlib.suppress(fmt.FormatError):
            out["invoice.amount"] = fmt.parse_money(printed["invoice.amount"], amount_currency)
    # An invoice deducting an advance received: the balance it says is due (ADR 0121), which is
    # what may be drawn under an LC.
    if printed.get("totals.amount_due") and amount_currency:
        with contextlib.suppress(fmt.FormatError):
            out[AMOUNT_DUE_FIELD] = fmt.parse_money(printed["totals.amount_due"], amount_currency)
    number("totals.net_weight_kg", "goods.net_weight_kg")
    number("totals.gross_weight_kg", "goods.gross_weight_kg")
    if printed.get("totals.packages", "").isdigit():
        out["goods.packages_count"] = int(printed["totals.packages"])
    numbers = _indexed(printed, "containers", "number")
    if numbers:
        out["container.numbers"] = numbers
    seals = [s.strip() for v in _indexed(printed, "containers", "seals") for s in v.split(",")]
    if any(seals):
        out["container.seals"] = [s for s in seals if s]
    hs = set(_indexed(printed, "lines", "hs_code"))
    if len(hs) == 1:
        out["goods.hs_code"] = hs.pop()
    return out


def _indexed(printed: Mapping[str, str], group: str, name: str) -> list[str]:
    found: list[tuple[int, str]] = []
    for key, value in printed.items():
        parts = key.split(".")
        if len(parts) == 3 and parts[0] == group and parts[2] == name and parts[1].isdigit():
            found.append((int(parts[1]), value))
    return [v for _, v in sorted(found)]


def stored_field_value(normalized: Any, value_text: str | None) -> FieldData | None:
    """A reviewed field's value as matrix data (JSON numbers become exact decimals)."""
    value: Any = normalized if normalized is not None else value_text
    if isinstance(value, float):
        value = Decimal(str(value))
    if isinstance(value, dict) and "value" in value and len(value) <= 3:
        value = value["value"]
    try:
        return SourceValue.model_validate({"value": value}).value
    except ValidationError:
        return None


def build_matrix(sources: Iterable[Source]) -> dict[str, dict[str, SourceValue]]:
    matrix: dict[str, dict[str, SourceValue]] = {}
    for source in sources:
        for key, value in source.values.items():
            matrix.setdefault(key, {})[source.key] = SourceValue(
                value=value,
                document_id=source.document_id,
                evidence_ref=source.evidence.get(key, f"{source.key.lower()}:{key}")[:500],
            )
    return matrix
