"""`open_shipments`: rows with the same shipment number are one shipment, each row optionally a
cargo line (ADR 0112, 0113).

Created through the `ShipmentCoordinator` (ADR 0002): the shipment (keeping its number), its cargo
lines (linked to the order's line of that product, so fulfilment counts them), the opening
balance of its tracks (`OpeningBalanceRecorded`, audited, ADR 0113), then its containers and BL
through the ordinary proposals. A shipment number that exists is a duplicate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.core import copy
from app.core.constants import TradeDirection
from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.core.numbering import DEFAULT_SERIES
from app.core.order_constants import SalesOrderStatus
from app.core.shipment_constants import (
    PARALLEL_TRACKS,
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentStatus,
    Track,
    TransportMode,
)
from app.core.shipment_status import TrackSnapshot, position
from app.packs.registry import get_pack
from app.repositories.imports import OrderLineFact
from app.schemas.shipment import ContainerCreate, ShipmentCreate, ShipmentLineCreate
from app.schemas.shipment_execution import TransportDocumentCreate
from app.services.imports.importers import RecordMarker
from app.services.imports.kinds import spec_for
from app.services.imports.links import PartyDirectory
from app.services.imports.opening.context import OpeningContext, Shipments
from app.services.imports.opening.grouped import GroupedImporter, Lines
from app.services.imports.opening.loading import line_unit, load_parties, load_products
from app.services.imports.opening.orders import PAYMENT_CHOICES, PAYMENT_METHODS, schema_error
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import (
    Numbering,
    OrderDirectory,
    OrderRef,
    ProductDirectory,
    ProductRef,
    ShipmentDirectory,
    WorkspaceFacts,
    resolve_buyer,
)
from app.services.imports.parsing import parse_words
from app.services.imports.values import RowError, validated
from app.services.shipments import tracks
from app.services.shipments.proposals import (
    ContainerAdded,
    LineAdded,
    OpeningBalanceRecorded,
    TransportDocumentRecorded,
)
from app.validators.units import IncompatibleUnitsError, convert

F = ImportField
DEFAULTS = {key: (template, reset.value) for key, (template, reset) in DEFAULT_SERIES.items()}
DIRECTIONS = {
    "export": TradeDirection.EXPORT, "exp": TradeDirection.EXPORT, "outbound": TradeDirection.EXPORT,
    "import": TradeDirection.IMPORT, "imp": TradeDirection.IMPORT, "inbound": TradeDirection.IMPORT,
}  # fmt: skip
MODES = {
    "sea": TransportMode.SEA, "ocean": TransportMode.SEA, "vessel": TransportMode.SEA,
    "air": TransportMode.AIR, "road": TransportMode.ROAD, "truck": TransportMode.ROAD,
    "rail": TransportMode.RAIL, "multimodal": TransportMode.MULTIMODAL,
}  # fmt: skip
STATE_FIELDS: dict[Track, ImportField] = {
    Track.OPS: F.OPS_STATE,
    Track.DOCUMENTS: F.DOCUMENTS_STATE,
    Track.MONEY: F.MONEY_STATE,
    Track.REGULATORY: F.REGULATORY_STATE,
}
_EXTRA_WORDS: dict[Track, dict[str, str]] = {
    Track.OPS: {
        "in transit": OpsState.SAILED, "at sea": OpsState.SAILED, "shipped": OpsState.SAILED,
        "departed": OpsState.SAILED, "ready": OpsState.CARGO_READY, "gate in": OpsState.GATED_IN,
        "loaded": OpsState.GATED_IN, "delivered": OpsState.DELIVERED,
    },
    Track.DOCUMENTS: {"with bank": DocumentsState.RELEASED, "done": DocumentsState.APPROVED},
    Track.MONEY: {"part paid": MoneyState.PARTLY_PAID, "unpaid": MoneyState.INVOICED},
    Track.REGULATORY: {
        "post shipment pending": RegulatoryState.POST_SHIPMENT,
        "filed": RegulatoryState.FILED, "na": RegulatoryState.NOT_APPLICABLE,
        "n a": RegulatoryState.NOT_APPLICABLE,
    },
}  # fmt: skip
SAILED_AT = position(Track.OPS, OpsState.SAILED)
# Where a cross-track conflict is reported (ADR 0113 §3).
CONFLICT_FIELDS = {
    tracks.Requirement.track(Track.REGULATORY, RegulatoryState.CLEARED): F.REGULATORY_STATE,
    tracks.Requirement.track(Track.OPS, OpsState.SAILED): F.OPS_STATE,
    tracks.Requirement.track(Track.MONEY, MoneyState.REALISED): F.MONEY_STATE,
}


def state_words(track: Track) -> dict[str, str]:
    """A track's states by their code and label, plus common spreadsheet words."""
    words: dict[str, str] = {}
    for state, label in copy.TRACK_STATE_LABELS[track.value].items():
        words[parse_words(state)] = state
        words[parse_words(label)] = state
    words.update(_EXTRA_WORDS.get(track, {}))
    return words


def noon(day: date | None) -> datetime | None:
    """A date as a time that is the same day in every time zone people work in."""
    return datetime.combine(day, time(12), tzinfo=UTC) if day is not None else None


@dataclass(frozen=True)
class ShipmentHeader:
    number: str
    create: ShipmentCreate
    order: OrderRef | None
    states: dict[Track, str]
    containers: tuple[str, ...]
    bl_number: str | None


@dataclass(frozen=True)
class CargoLine:
    product: ProductRef
    quantity: Decimal
    unit: str
    order_line_id: uuid.UUID | None


class OpenShipmentImporter(GroupedImporter[ShipmentHeader, CargoLine | None]):
    duplicate_code = "shipment_number"

    def __init__(self, ctx: OpeningContext, shipments: Shipments, marker: RecordMarker) -> None:
        super().__init__(spec_for(ImportKind.OPEN_SHIPMENTS), marker)
        self._ctx = ctx
        self._target = shipments
        self._products = ProductDirectory(())
        self._parties = PartyDirectory(())
        self._orders = OrderDirectory((), ())
        self._shipments = ShipmentDirectory(())
        self._ports: frozenset[str] = frozenset()
        self._numbering = Numbering()
        self._workspace: WorkspaceFacts | None = None

    async def load(self) -> None:
        self._products = await load_products(self._ctx)
        self._parties = await load_parties(self._ctx)
        self._orders = OrderDirectory(
            await self._ctx.lookup.orders(), await self._ctx.lookup.order_lines()
        )
        self._shipments = ShipmentDirectory(await self._ctx.lookup.shipments())
        self._ports = await self._ctx.lookup.port_codes()
        self._numbering = Numbering.of(await self._ctx.lookup.series(), DEFAULTS)
        self._workspace = await self._ctx.workspace()

    # ---------------------------------------------------------------- header

    def check_header(self, reader: RowReader) -> ShipmentHeader | None:
        ws = self._workspace
        assert ws is not None
        number = reader.text(F.SHIPMENT_NUMBER, required=True, max_len=40)
        direction = (
            reader.choice(F.TRADE_DIRECTION, DIRECTIONS, choices="export or import.")
            or TradeDirection.EXPORT
        )
        if number is not None and self._shipments.taken(number) is None:
            series = "shipment" if direction is TradeDirection.EXPORT else "import_shipment"
            self._numbering.check(reader, F.SHIPMENT_NUMBER, number, [series], ws)
        buyer = resolve_buyer(self._parties, reader, what="shipment")
        order = self._order(reader, buyer.party_id if buyer is not None else None)
        mode = (
            reader.choice(F.MODE, MODES, choices="sea, air, road, rail or multimodal.")
            or TransportMode.SEA
        )
        pol = reader.port(F.POL, self._ports)
        pod = reader.port(F.POD, self._ports)
        origin = reader.country(F.ORIGIN_COUNTRY)
        destination = reader.country(F.DESTINATION_COUNTRY, required=True)
        incoterm = reader.incoterm(F.INCOTERM, required=True)
        place = reader.text(F.INCOTERM_PLACE, max_len=200)
        method = reader.choice(
            F.PAYMENT_METHOD, PAYMENT_METHODS, choices=PAYMENT_CHOICES, required=True
        )
        etd = reader.date(F.ETD)
        eta = reader.date(F.ETA)
        if etd and eta and eta < etd:
            reader.fail(F.ETA, "date_order", other=f"the ETD ({etd:%d/%m/%Y})")
        containers = reader.containers(F.CONTAINER_NUMBERS)
        bl_number = reader.text(F.BL_NUMBER, max_len=64)
        notes = reader.text(F.NOTES, max_len=5000)
        states = self._states(reader, direction, ws)
        if reader.errors or None in (number, buyer, destination, incoterm, method):
            return None
        assert number is not None
        assert buyer is not None
        assert method is not None
        create = validated(
            ShipmentCreate,
            {
                "trade_direction": direction,
                "customer_id": buyer.party_id,
                "mode": mode,
                "origin_country": origin,
                "destination_country": destination,
                "pol": pol,
                "pod": pod,
                "incoterm": incoterm.value if incoterm is not None else None,
                "incoterm_place": place,
                "payment_method": method.value,
                "sales_order_id": order.id if order is not None else None,
                "etd": noon(etd),
                "eta": noon(eta),
                "notes": notes,
            },
            reader.errors,
            {
                "incoterm": F.INCOTERM,
                "incoterm_place": F.INCOTERM_PLACE,
                "eta": F.ETA,
                "etd": F.ETD,
                "notes": F.NOTES,
            },
            F.INCOTERM,
        )
        if create is None:
            return None
        return ShipmentHeader(number, create, order, states, tuple(containers), bl_number)

    def _order(self, reader: RowReader, customer_id: uuid.UUID | None) -> OrderRef | None:
        if not reader.has(F.ORDER_NUMBER):
            return None
        found = self._orders.resolve(reader.values[F.ORDER_NUMBER], F.ORDER_NUMBER)
        if isinstance(found, RowError):
            reader.errors.append(found)
            return None
        if customer_id is not None and found.customer_id != customer_id:
            reader.fail(F.ORDER_NUMBER, "order_other_buyer", order=found.ref)
            return None
        if found.status in (SalesOrderStatus.CANCELLED, SalesOrderStatus.CLOSED):
            status = copy.ORDER_STATUS_LABELS.get(found.status, found.status).lower()
            reader.fail(F.ORDER_NUMBER, "order_closed", order=found.ref, status=status)
            return None
        return found

    def _states(
        self, reader: RowReader, direction: TradeDirection, ws: WorkspaceFacts
    ) -> dict[Track, str]:
        realises = get_pack(ws.country).realisation_for(direction) is not None
        states: dict[Track, str] = {}
        for track in PARALLEL_TRACKS:
            target = STATE_FIELDS[track]
            labels = ", ".join(copy.TRACK_STATE_LABELS[track.value].values()).lower()
            state = reader.choice(
                target,
                state_words(track),
                choices=f"Use one of: {labels}.",
                required=track is Track.OPS,
            )
            if state is None:
                continue
            if state == MoneyState.REALISED and not realises:
                reader.fail(
                    target,
                    "state_not_available",
                    value=reader.values[target].strip(),
                    why=copy.OPENING_STATE_CONFLICTS["money_realised"],
                )
                continue
            states[track] = state
        if reader.errors:
            return states
        ops = states.get(Track.OPS, tracks.INITIAL_STATES[Track.OPS])
        if Track.REGULATORY not in states and (
            (direction is TradeDirection.EXPORT and position(Track.OPS, ops) >= SAILED_AT)
            or (direction is TradeDirection.IMPORT and ops == OpsState.DELIVERED)
        ):
            # A blank customs status is the least the cargo's movement implies (ADR 0113 §3).
            states[Track.REGULATORY] = RegulatoryState.CLEARED.value
        snapshot = TrackSnapshot(
            status=ShipmentStatus.OPEN,
            ops=OpsState(states.get(Track.OPS, tracks.INITIAL_STATES[Track.OPS])),
            documents=DocumentsState(
                states.get(Track.DOCUMENTS, tracks.INITIAL_STATES[Track.DOCUMENTS])
            ),
            money=MoneyState(states.get(Track.MONEY, tracks.INITIAL_STATES[Track.MONEY])),
            regulatory=RegulatoryState(
                states.get(Track.REGULATORY, tracks.INITIAL_STATES[Track.REGULATORY])
            ),
            trade_direction=direction,
            realisation_required=realises,
        )
        for conflict in tracks.opening_conflicts(snapshot):
            reader.fail(
                CONFLICT_FIELDS.get(conflict, F.OPS_STATE),
                "states_conflict",
                why=copy.OPENING_STATE_CONFLICTS.get(conflict, conflict),
            )
        return {t: s for t, s in states.items() if s != tracks.INITIAL_STATES[t]}

    # ---------------------------------------------------------------- lines

    def check_line(self, reader: RowReader, header: ShipmentHeader | None) -> CargoLine | None:
        if not (reader.has(F.SKU) or reader.has(F.QUANTITY)):
            return None
        sku = reader.text(F.SKU, required=True, max_len=64)
        quantity = reader.quantity(F.QUANTITY, required=True)
        product: ProductRef | None = None
        if sku is not None:
            found = self._products.resolve(sku)
            if isinstance(found, RowError):
                reader.errors.append(found)
            else:
                product = found
        if product is None:
            return None
        order = header.order if header is not None else None
        if order is None:
            unit = line_unit(reader, product)
            if unit is None or quantity is None:
                return None
            return CargoLine(product, quantity, unit, None)
        unit = reader.unit(F.UNIT) or product.unit
        line = self._order_line(reader, order, product, unit)
        if line is None or quantity is None or reader.errors:
            return None
        return CargoLine(product, quantity, unit, line.id)

    @staticmethod
    def _order_line(
        reader: RowReader, order: OrderRef, product: ProductRef, unit: str
    ) -> OrderLineFact | None:
        """The order's one line of this product whose unit the cargo converts to."""
        candidates = []
        for line in order.lines:
            if line.product_id != product.id:
                continue
            try:
                convert(Decimal(1), unit, line.unit)
            except (IncompatibleUnitsError, ValueError):
                continue
            candidates.append(line)
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            reader.fail(F.SKU, "order_line_not_found", order=order.ref, value=product.sku)
        else:
            reader.fail(
                F.SKU,
                "order_line_ambiguous",
                order=order.ref,
                value=product.sku,
                count=len(candidates),
            )
        return None

    def existing(self, value: str) -> tuple[uuid.UUID, str] | None:
        found = self._shipments.taken(value)
        return (found.id, found.ref) if found is not None else None

    # ---------------------------------------------------------------- create

    async def create(
        self, header: ShipmentHeader, lines: Lines[CargoLine | None]
    ) -> tuple[ImportedSubject, uuid.UUID]:
        try:
            proposals: list[Any] = [
                LineAdded(
                    line=ShipmentLineCreate(
                        product_id=line.product.id,
                        sales_order_line_id=line.order_line_id,
                        description=line.product.name,
                        quantity=line.quantity,
                        quantity_unit=line.unit,
                    )
                )
                for _, line in lines
                if line is not None
            ]
            if header.states:
                proposals.append(
                    OpeningBalanceRecorded(
                        states=header.states,
                        reason=copy.OPENING_BALANCES["imported_summary"].format(
                            filename=self._ctx.filename
                        )[:500],
                    )
                )
            proposals += [
                ContainerAdded(container=ContainerCreate(container_number=number))
                for number in header.containers
            ]
            if header.bl_number:
                proposals.append(
                    TransportDocumentRecorded(
                        document=TransportDocumentCreate(number=header.bl_number)
                    )
                )
        except ValidationError as exc:
            raise schema_error(exc) from exc
        shipment = await self._target.create(header.create, ref=header.number)
        for proposal in proposals:
            await self._target.apply(shipment.id, proposal)
        return ImportedSubject.SHIPMENT, shipment.id
