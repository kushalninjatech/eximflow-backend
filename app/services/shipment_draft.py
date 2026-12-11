"""Resolvers of the `shipment_booking` and `packing_list` draft kinds (ADR 0456; #694).

Code fills what the model must not: the carrier and forwarder (the person's, or the shipment's
current booking), the instants (a time as written, read in the port's time zone), the shipment
line of each package row, and the checks a row's weights and package numbers need. Each function
runs after the paths the person filled were dropped from the offers (lesson s11) and reads the
person's value first (`checks.prefer_current`). They mutate `offers` and return the gaps.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation

from pydantic import JsonValue

from app.ai.drafts import checks, local_time
from app.ai.drafts.checks import Evidence, Gap, Offer
from app.core import copy
from app.repositories.ai_draft import PortFacts, ShipmentFacts

ARRIVAL = "eta"
TIME_PATHS = ("etd", "eta", "si_cutoff", "vgm_cutoff", "doc_cutoff", "cy_cutoff", "dg_cutoff")
_WEIGHTS = ("net_weight_per_package", "gross_weight_per_package")


def _record(
    path: str, value: str, record_type: str, record_id: uuid.UUID, label: str, display: str
) -> Offer:
    evidence = [
        Evidence(
            kind="record", source_label=label, record_type=record_type, record_id=str(record_id)
        )
    ]
    return Offer(path, value, 1.0, evidence, display=display)


def booking_parties(
    shipment: ShipmentFacts | None,
    offers: dict[str, Offer],
    current: Mapping[str, JsonValue] | None,
) -> list[Gap]:
    """`carrier_id` / `forwarder_id` only from the shipment's current booking, never from text."""
    if shipment is None or shipment.booking_id is None:
        return []
    label = copy.AI_DRAFTS["source_shipment_booking"].format(ref=shipment.ref)
    for path, value in (
        ("carrier_id", shipment.carrier_id),
        ("forwarder_id", shipment.forwarder_id),
    ):
        if value is not None and not checks.is_filled(current, path):
            offers[path] = _record(path, str(value), "booking", shipment.booking_id, label, label)
    return []


def _port_for(shipment: ShipmentFacts | None, path: str) -> PortFacts | None:
    if shipment is None:
        return None
    return shipment.pod if path == ARRIVAL else shipment.pol


def port_times(
    shipment: ShipmentFacts | None,
    offers: dict[str, Offer],
    current: Mapping[str, JsonValue] | None,
    context: str,
) -> list[Gap]:
    """Times as written to UTC instants: the loading port's zone for the cut-offs and ETD, the
    discharge port's for the ETA; an explicit offset in the text wins; no zone is `missing`."""
    gaps: list[Gap] = []
    for path in TIME_PATHS:
        offer = offers.get(path)
        if offer is None:
            continue
        port = _port_for(shipment, path)
        zone = port.time_zone if port is not None else None
        known = local_time.instant(offer.value)
        try:
            if known is not None:
                utc = known
            else:
                if not local_time.digits_in(offer.value, context):
                    raise local_time.TimeProblemError("invalid_value")  # not what the source writes
                utc = local_time.to_utc(offer.value, context=context, zone=zone).utc
        except local_time.TimeProblemError as problem:
            del offers[path]
            gaps.append(Gap(path, problem.reason))
            continue
        shown = local_time.local_text(utc, zone)
        if zone and port is not None:
            shown = f"{shown} ({port.name})"
        offers[path] = Offer(
            path,
            utc.isoformat(),
            offer.confidence,
            offer.evidence,
            reasoning=offer.reasoning,
            display=shown,
        )
    start = _instant(checks.prefer_current(current, offers, "etd"))
    end = _instant(checks.prefer_current(current, offers, "eta"))
    if start is not None and end is not None and end < start:
        for path in ("etd", "eta"):
            if offers.pop(path, None) is not None:
                gaps.append(Gap(path, "invalid_value"))
    return gaps


def _instant(value: JsonValue) -> datetime | None:
    return local_time.instant(value) if isinstance(value, str) else None


def _norm(text: str | None) -> str | None:
    return " ".join(text.split()).casefold() if text and text.strip() else None


def shipment_lines(
    shipment: ShipmentFacts | None,
    read: Mapping[str, Offer],
    offers: dict[str, Offer],
    current: Mapping[str, JsonValue] | None,
    limit: int,
) -> list[Gap]:
    """`packages.N.shipment_line_id`: the line whose product name, SKU or description is exactly
    `line_ref` (case-insensitive); else the shipment's only line; else `no_shipment_line`."""
    gaps: list[Gap] = []
    lines = shipment.lines if shipment is not None else ()
    for n in range(limit):
        path = f"packages.{n}.shipment_line_id"
        ref = read.get(f"packages.{n}.line_ref")
        if checks.is_filled(current, path):
            continue
        if ref is None and not any(p.startswith(f"packages.{n}.") for p in offers):
            continue
        found = None
        exact = False
        if ref is not None:
            want = _norm(ref.value)
            hits = [
                ln
                for ln in lines
                if want in {_norm(ln.product_name), _norm(ln.sku), _norm(ln.description)}
            ]
            if len(hits) == 1:
                found, exact = hits[0], True
            elif not hits and len(lines) == 1:
                found = lines[0]
        elif len(lines) == 1:
            found = lines[0]
        if found is None:
            gaps.append(Gap(path, "no_shipment_line"))
            continue
        label = copy.AI_DRAFTS["source_shipment_line"].format(no=found.line_no)
        offer = _record(
            path,
            str(found.id),
            "shipment_line",
            found.id,
            label,
            f"{found.line_no}. {found.description}",
        )
        if ref is not None:
            offer.evidence = [*ref.evidence, *offer.evidence]
            offer.confidence = ref.confidence if exact else min(ref.confidence, 0.7)
        offers[path] = offer
    return gaps


def _decimal(value: JsonValue) -> Decimal | None:
    if value is None or isinstance(value, bool | list | dict):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def packing_rows(
    offers: dict[str, Offer], current: Mapping[str, JsonValue] | None, limit: int
) -> list[Gap]:
    """A row with gross below net, a last package below the first, or package numbers that
    overlap another row: the offered values go to `invalid_value` (the person's are not touched).
    Totals are not offered at all: the packing-list service computes them."""
    gaps: list[Gap] = []

    def drop(n: int, *names: str) -> None:
        for name in names:
            path = f"packages.{n}.{name}"
            if offers.pop(path, None) is not None:
                gaps.append(Gap(path, "invalid_value"))

    def value(n: int, name: str) -> Decimal | None:
        return _decimal(checks.prefer_current(current, offers, f"packages.{n}.{name}"))

    ranges: list[tuple[Decimal, Decimal, int]] = []
    for n in range(limit):
        net, gross = (value(n, w) for w in _WEIGHTS)
        if net is not None and gross is not None and gross < net:
            drop(n, *_WEIGHTS)
        first, last = value(n, "package_from"), value(n, "package_to")
        if first is not None and last is not None:
            if last < first:
                drop(n, "package_from", "package_to")
            else:
                ranges.append((first, last, n))
    ranges.sort()
    reach: Decimal | None = None
    for first, last, n in ranges:
        if reach is not None and first <= reach:
            drop(n, "package_from", "package_to")
            continue
        reach = last if reach is None else max(reach, last)
    return gaps
