"""Duplicate a shipment as a new planning shipment (BM-92, SHP-22).

The copy goes through the normal create path (`ShipmentCoordinator.create`, the same one behind
`ShipmentService.create`), so numbering, Incoterm defaults (ADR 0090), the status tracks, audit
and events behave as for any new shipment. Bookings, containers, milestones, trips, documents,
tasks, messages, tracking, statuses and the sales order / LC links are never copied. Archived
parties and products of the source are left out and reported in `skipped`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time
from typing import Any

from pydantic import ValidationError

from app.core import copy
from app.core.constants import AuditAction
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.shipment import Shipment, ShipmentLine
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment import ShipmentCreate, ShipmentLineCreate
from app.schemas.shipment_duplicate import (
    ShipmentDuplicateRequest,
    ShipmentDuplicateResult,
    SkippedReference,
)
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import LineAdded

SUBJECT = "shipment"

# Optional parties and insurance responsibility (the customer is required on every shipment).
PARTY_FIELDS = (
    "shipper_id",
    "consignee_id",
    "notify_party_id",
    "forwarder_id",
    "cha_id",
    "insurance_responsibility",
)
PARTY_RECORD_FIELDS = PARTY_FIELDS[:5]
# Text the person typed for a party that isn't a record: nothing to archive, so copied as is.
PARTY_TEXT_FIELDS = ("consignee_text", "notify_text")
# Route and terms that are optional on a shipment.
ROUTE_FIELDS = (
    "mode",
    "origin_country",
    "place_of_receipt",
    "pol",
    "pod",
    "place_of_delivery",
    "incoterm_place",
    "freight_terms",
)
# Always carried: a shipment can't exist without them.
REQUIRED_FIELDS = (
    "trade_direction",
    "customer_id",
    "destination_country",
    "incoterm",
    "payment_method",
)
# Carried with the commercial terms: neither is a party nor a route.
TERMS_FIELDS = ("payment_terms_days", "packing_material", "is_fcl")
LINE_FIELDS = (
    "product_id",
    "description",
    "hs_code",
    "quantity",
    "quantity_unit",
    "packages_count",
    "package_type",
    "net_weight",
    "gross_weight",
    "weight_unit",
    "volume",
    "volume_unit",
    "value_amount",
    "value_currency",
    "origin_country",
    "marks_and_numbers",
    "tax_rate_pct",  # --- #640 line tax rate (ADR 0745)
)


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def create_values(source: Shipment, flags: ShipmentDuplicateRequest) -> dict[str, Any]:
    """The `ShipmentCreate` fields of the copy, before archived parties are dropped."""
    values: dict[str, Any] = {name: getattr(source, name) for name in REQUIRED_FIELDS}
    values.update({name: getattr(source, name) for name in TERMS_FIELDS})
    if flags.copy_parties:
        values.update(
            {name: _enum_value(getattr(source, name)) for name in PARTY_FIELDS + PARTY_TEXT_FIELDS}
        )
    if flags.copy_route:
        values.update({name: _enum_value(getattr(source, name)) for name in ROUTE_FIELDS})
        values["trade_flow"] = source.trade_flow
    if flags.etd is not None:
        values["etd"] = datetime.combine(flags.etd, time.min, tzinfo=UTC)
    return values


def line_values(line: ShipmentLine) -> dict[str, Any]:
    """The cargo line fields of the copy; the sales order line link is never copied."""
    return {name: getattr(line, name) for name in LINE_FIELDS}


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    return str(errors[0].get("msg", "Not valid.")).removeprefix("Value error, ")


class ShipmentDuplicateService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._coordinator = coordinator

    async def duplicate(
        self, shipment_id: uuid.UUID, data: ShipmentDuplicateRequest
    ) -> ShipmentDuplicateResult:
        source = await self._r.shipments.get_live(shipment_id)
        if source is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        skipped: list[SkippedReference] = []
        values = create_values(source, data)
        if await self._r.parties.get_live(source.customer_id) is None:
            raise UnprocessableError(
                copy.SHIPMENT["duplicate_customer_archived"],
                details={"code": "customer_archived", "party_id": str(source.customer_id)},
            )
        for name in PARTY_RECORD_FIELDS:
            party_id = values.get(name)
            if party_id is not None and await self._r.parties.get_live(party_id) is None:
                values[name] = None
                skipped.append(SkippedReference(kind="party", id=party_id))
        try:
            create = ShipmentCreate(**values)
        except ValidationError as exc:
            raise UnprocessableError(
                _first_error(exc), details={"code": "shipment_invalid"}
            ) from exc
        cargo_lines: list[ShipmentLineCreate] = []
        if data.copy_lines:
            for line in await self._r.lines.for_shipment(source.id):
                cargo, dropped = await self._cargo(line)
                if dropped is not None:
                    skipped.append(dropped)
                cargo_lines.append(cargo)
        created = await self._coordinator.create(create)
        for cargo in cargo_lines:
            created = (await self._coordinator.apply(created.id, LineAdded(line=cargo))).shipment
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=created.id,
            summary=f"Duplicated shipment {source.ref} as {created.ref}",
        )
        await self._r.events.append(
            self._ctx,
            type="shipment.duplicated",
            subject_type=SUBJECT,
            subject_id=created.id,
            payload={"source_id": str(source.id), "created_id": str(created.id)},
        )
        return ShipmentDuplicateResult(shipment=created, skipped=_unique(skipped))

    async def _cargo(
        self, line: ShipmentLine
    ) -> tuple[ShipmentLineCreate, SkippedReference | None]:
        values = line_values(line)
        dropped: SkippedReference | None = None
        product_id = values["product_id"]
        if product_id is not None and await self._r.products.get_live(product_id) is None:
            values["product_id"] = None
            dropped = SkippedReference(kind="product", id=product_id)
        try:
            return ShipmentLineCreate(**values), dropped
        except ValidationError as exc:
            raise UnprocessableError(
                _first_error(exc), details={"code": "line_invalid", "line_no": line.line_no}
            ) from exc


def _unique(items: list[SkippedReference]) -> list[SkippedReference]:
    seen: set[tuple[str, uuid.UUID]] = set()
    out: list[SkippedReference] = []
    for item in items:
        key = (item.kind, item.id)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out
