"""Price lists (PRL-01..04) and the price lookup that pre-fills a quotation line (QUO-02), ADR 0083.

A list is a record subject (`price_list`): every write is audited on it with field changes and
emits a `price_list.*` event; it is archived, never deleted (ADR 0074), and archived lists refuse
writes (409 `subject_archived`). Order of answers on a write: role (403, router), the list in this
workspace (404), archived (409), then the version (412/428).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PreconditionRequiredError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.permissions import Permission
from app.core.pricing_constants import (
    PRICE_LIST_SERIES,
    CandidateOutcome,
    PriceListStatus,
)
from app.core.tenancy import TenantContext
from app.models.price_list import PriceList, PriceListBreak, PriceListLine
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.price_list import BuyerRef, LineRow, PriceListRepository
from app.repositories.product_catalog import CatalogReferenceRepository, ProductUnitRepository
from app.schemas.pagination import Page
from app.schemas.price_list import (
    BulkUpdate,
    BulkUpdateResult,
    BuyerRefRead,
    PriceBreakRead,
    PriceCandidateRead,
    PriceChangeRead,
    PriceListClone,
    PriceListCreate,
    PriceListDetail,
    PriceListLineRead,
    PriceListLinesWrite,
    PriceListLineWrite,
    PriceListRead,
    PriceListUpdate,
    PriceLookupQuery,
    PriceLookupRead,
    PriceMatchRead,
)
from app.services.numbering_service import NumberingService
from app.services.price_list_math import adjust_price, convert_price
from app.services.price_lookup import (
    Candidate,
    LineFacts,
    ListFacts,
    LookupQuery,
    evaluate,
)
from app.services.product_catalog_service import converter_for, unit_facts
from app.services.product_units import with_custom_units
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "price_list"
# The history entry of a grid save names at most this many changed prices.
MAX_LINE_CHANGES = 200

type LineKey = tuple[uuid.UUID, uuid.UUID | None, str]


class PriceListService:
    def __init__(
        self,
        ctx: TenantContext,
        lists: PriceListRepository,
        units: ProductUnitRepository,
        reference: CatalogReferenceRepository,
        audit: AuditRepository,
        events: EventRepository,
        numbering: NumberingService,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._lists = lists
        self._units = units
        self._reference = reference
        self._audit = audit
        self._events = events
        self._numbering = numbering
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        *,
        status: PriceListStatus | None = None,
        currency: str | None = None,
        q: str | None = None,
        buyer_id: uuid.UUID | None = None,
        product_id: uuid.UUID | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PriceListRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._lists.search(
            status=status.value if status else None,
            currency=currency,
            q=q,
            buyer_id=buyer_id,
            product_id=product_id,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        ids = [r.id for r in rows]
        buyers = await self._lists.buyers_of(ids)
        counts = await self._lists.line_counts(ids)
        return Page(
            items=[_read(r, buyers[r.id], counts.get(r.id, 0)) for r in rows],
            next_cursor=next_cursor,
        )

    async def get(self, list_id: uuid.UUID) -> PriceListDetail:
        """Archived lists stay readable."""
        return await self._detail(await self._require(list_id))

    async def _summary(self, pl: PriceList) -> PriceListRead:
        buyers = (await self._lists.buyers_of([pl.id]))[pl.id]
        return _read(pl, buyers, (await self._lists.line_counts([pl.id])).get(pl.id, 0))

    async def _detail(self, pl: PriceList) -> PriceListDetail:
        buyers = (await self._lists.buyers_of([pl.id]))[pl.id]
        lines = await self._lists.lines_of(pl.id)
        breaks = await self._lists.breaks_of([r.line.id for r in lines])
        return PriceListDetail.model_validate(
            {
                **_read(pl, buyers, len(lines)).model_dump(),
                "lines": [_line_read(r, breaks[r.line.id]) for r in lines],
            }
        )

    # ---------------------------------------------------------------- header writes

    async def create(self, data: PriceListCreate) -> PriceListDetail:
        buyer_ids = list(dict.fromkeys(data.buyer_ids or []))
        await self._check_buyers(buyer_ids)
        pl = await self._lists.add(
            PriceList(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                ref=await self._numbering.next(PRICE_LIST_SERIES),
                name=data.name,
                status=PriceListStatus.DRAFT.value,
                currency=data.currency,
                incoterm=data.incoterm.value if data.incoterm else None,
                incoterm_place=data.incoterm_place,
                valid_from=data.valid_from,
                valid_to=data.valid_to,
                countries=sorted(set(data.countries or [])),
                notes=data.notes,
            )
        )
        await self._lists.set_buyers(self._ctx.tenant_id, pl.id, buyer_ids)
        await self._lists.refresh(pl)
        detail = await self._detail(pl)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=pl.id,
            summary=f"Added price list {pl.ref} {pl.name}",
            changes=changes_between({}, _header_audit(detail), fields=set(_header_audit(detail))),
        )
        await self._events.append(
            self._ctx,
            type="price_list.created",
            subject_type=SUBJECT,
            subject_id=pl.id,
            payload={"ref": pl.ref, "name": pl.name, "currency": pl.currency},
        )
        return detail

    async def update(
        self, list_id: uuid.UUID, data: PriceListUpdate, *, expected_version: int
    ) -> PriceListDetail:
        pl = await self._require(list_id, lock=True, write=True)
        ensure_version(expected_version, pl.version)
        before = _header_audit(await self._summary(pl))
        changes = data.model_dump(exclude_unset=True)
        line_count = (await self._lists.line_counts([pl.id])).get(pl.id, 0)
        if "currency" in changes and changes["currency"] != pl.currency and line_count:
            raise ConflictError(
                copy.PRICE_LISTS["currency_has_lines"].format(currency=pl.currency),
                details={"code": "currency_has_lines"},
            )
        status = changes.get("status")
        if status == PriceListStatus.ACTIVE and line_count == 0:
            raise ConflictError(
                copy.PRICE_LISTS["activate_empty"], details={"code": "price_list_empty"}
            )
        valid_from = changes.get("valid_from", pl.valid_from)
        valid_to = changes.get("valid_to", pl.valid_to)
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            raise UnprocessableError(
                "The list can't end before it starts.", details={"code": "validity_order"}
            )
        if "buyer_ids" in changes:
            buyer_ids = list(dict.fromkeys(data.buyer_ids or []))
            await self._check_buyers(buyer_ids)
            await self._lists.set_buyers(self._ctx.tenant_id, pl.id, buyer_ids)
        for field in ("name", "currency", "incoterm_place", "valid_from", "valid_to", "notes"):
            if field in changes:
                setattr(pl, field, changes[field])
        if "incoterm" in changes:
            pl.incoterm = data.incoterm.value if data.incoterm else None
        if "status" in changes and data.status is not None:
            pl.status = data.status.value
        if "countries" in changes:
            pl.countries = sorted(set(data.countries or []))
        pl.version += 1
        pl.updated_by = self._ctx.actor_id
        await self._lists.flush()
        await self._lists.refresh(pl)
        detail = await self._detail(pl)
        diff = changes_between(before, _header_audit(detail), fields=set(before))
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=pl.id,
                summary=f"Updated price list {pl.ref}",
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="price_list.updated",
                subject_type=SUBJECT,
                subject_id=pl.id,
                payload={"ref": pl.ref, "fields": sorted(diff)},
            )
        return detail

    async def delete(self, list_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive (ADR 0074). Nothing references a list by id (quotations keep a snapshot of the
        price and its source), so no open work blocks it; an archived list prices nothing."""
        pl = await self._require(list_id, lock=True, write=True)
        ensure_version(expected_version, pl.version)
        await self._set_archived(pl, archived=True)

    async def restore(self, list_id: uuid.UUID) -> PriceListDetail:
        ensure_can_see_archived(self._permissions, True)
        pl = await self._require(list_id, lock=True)
        if pl.archived_at is None:
            raise BadRequestError(copy.ARCHIVE["not_archived"])
        await self._set_archived(pl, archived=False)
        return await self._detail(pl)

    async def _set_archived(self, pl: PriceList, *, archived: bool) -> None:
        before = jsonable(pl.archived_at)
        at = clock.now() if archived else None
        pl.archived_at = at
        pl.version += 1
        pl.updated_by = self._ctx.actor_id
        await self._lists.flush()
        await self._lists.refresh(pl)
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=pl.id,
            summary=f"{'Archived' if archived else 'Restored'} price list {pl.ref}",
            changes={"archived_at": {"from": before, "to": jsonable(at)}},
        )
        await self._events.append(
            self._ctx,
            type="price_list.archived" if archived else "price_list.restored",
            subject_type=SUBJECT,
            subject_id=pl.id,
            payload={"ref": pl.ref, "name": pl.name},
        )

    # ---------------------------------------------------------------- lines

    async def put_lines(
        self, list_id: uuid.UUID, data: PriceListLinesWrite, *, expected_version: int
    ) -> PriceListDetail:
        """Replace the grid (PRL-02). Lines are validated as a whole first: every product and
        packing in this workspace and live, units that convert to the product's unit, no two lines
        for the same product, packing and unit."""
        pl = await self._require(list_id, lock=True, write=True)
        ensure_version(expected_version, pl.version)
        before = await self._snapshot(pl.id)
        rows = await self._built_lines(pl, data.lines)
        await self._lists.replace_lines(pl.id, rows)
        pl.version += 1
        pl.updated_by = self._ctx.actor_id
        await self._lists.flush()
        await self._lists.refresh(pl)
        after = await self._snapshot(pl.id)
        diff = _line_changes(before, after)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=pl.id,
                summary=f"Saved {len(rows)} line(s) of price list {pl.ref}",
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="price_list.lines_saved",
                subject_type=SUBJECT,
                subject_id=pl.id,
                payload={"ref": pl.ref, "lines": len(rows)},
            )
        return await self._detail(pl)

    async def _built_lines(
        self, pl: PriceList, lines: Sequence[PriceListLineWrite]
    ) -> builtins.list[tuple[PriceListLine, builtins.list[PriceListBreak]]]:
        product_ids = list(dict.fromkeys(line.product_id for line in lines))
        products = await self._lists.products(product_ids)
        unknown = [str(p) for p in product_ids if p not in products]
        if unknown:
            raise UnprocessableError(
                copy.PRICE_LISTS["product_unknown"],
                details={"code": "product_unknown", "product_ids": unknown},
            )
        archived = [str(p.id) for p in products.values() if p.archived_at is not None]
        if archived:
            raise UnprocessableError(
                copy.PRICE_LISTS["product_archived"],
                details={"code": "product_archived", "product_ids": archived},
            )
        packing_ids = list(dict.fromkeys(line.packing_id for line in lines if line.packing_id))
        packings = await self._lists.packings(packing_ids)
        bad_packings = [
            str(line.packing_id)
            for line in lines
            if line.packing_id is not None
            and (
                (packing := packings.get(line.packing_id)) is None
                or packing.product_id != line.product_id
                or packing.archived_at is not None
            )
        ]
        if bad_packings:
            raise UnprocessableError(
                copy.PRICE_LISTS["packing_unknown"],
                details={"code": "packing_unknown", "packing_ids": bad_packings},
            )
        units = await self._units.for_products(product_ids)
        facts = with_custom_units(
            unit_facts(await self._reference.units()), await self._reference.custom_units()
        )
        converters = {pid: converter_for(p, units[pid], facts) for pid, p in products.items()}
        seen: set[LineKey] = set()
        out: list[tuple[PriceListLine, list[PriceListBreak]]] = []
        for position, line in enumerate(lines):
            product = products[line.product_id]
            unit = line.unit or product.unit
            if converters[product.id].factor(unit) is None:
                raise UnprocessableError(
                    copy.PRICE_LISTS["unit_not_convertible"].format(
                        unit=unit, sku=product.sku, base=product.unit
                    ),
                    details={"code": "unit_not_convertible", "position": position},
                )
            key = (line.product_id, line.packing_id, unit)
            if key in seen:
                raise UnprocessableError(
                    copy.PRICE_LISTS["line_duplicate"],
                    details={"code": "line_duplicate", "position": position},
                )
            seen.add(key)
            row = PriceListLine(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                price_list_id=pl.id,
                product_id=line.product_id,
                packing_id=line.packing_id,
                unit=unit,
                moq=line.moq,
                unit_price=line.unit_price,
                position=position,
                notes=line.notes,
            )
            out.append(
                (
                    row,
                    [
                        PriceListBreak(
                            tenant_id=self._ctx.tenant_id,
                            line_id=row.id,
                            min_quantity=b.min_quantity,
                            unit_price=b.unit_price,
                        )
                        for b in sorted(line.breaks, key=lambda b: b.min_quantity)
                    ],
                )
            )
        return out

    async def _snapshot(self, list_id: uuid.UUID) -> dict[str, dict[str, Any]]:
        """The grid keyed for history: `<sku>[/<packing>]/<unit>` -> moq, price, breaks."""
        lines = await self._lists.lines_of(list_id)
        breaks = await self._lists.breaks_of([r.line.id for r in lines])
        return {
            _line_label(r): {
                "moq": jsonable(r.line.moq),
                "unit_price": jsonable(r.line.unit_price),
                "breaks": [
                    [jsonable(b.min_quantity), jsonable(b.unit_price)] for b in breaks[r.line.id]
                ],
            }
            for r in lines
        }

    # ---------------------------------------------------------------- bulk update and clone

    async def bulk_update(
        self, list_id: uuid.UUID, data: BulkUpdate, *, expected_version: int | None
    ) -> BulkUpdateResult:
        """PRL-03: change all or filtered prices by a percentage or an amount, rounded as asked.
        `preview` returns the changes without saving (no `If-Match` needed); applying needs it."""
        pl = await self._require(list_id, lock=not data.preview, write=True)
        if not data.preview:
            if expected_version is None:
                raise PreconditionRequiredError("Send the If-Match header from your last read.")
            ensure_version(expected_version, pl.version)
        lines = await self._lists.lines_of(pl.id)
        chosen = [r for r in lines if _selected(r, data)]
        if not chosen:
            raise UnprocessableError(
                copy.PRICE_LISTS["nothing_matched"], details={"code": "nothing_matched"}
            )
        breaks = await self._lists.breaks_of([r.line.id for r in chosen])

        def new(price: Decimal) -> Decimal:
            return adjust_price(
                price, data.method, data.value, step=data.rounding.step, mode=data.rounding.mode
            )

        changes: list[PriceChangeRead] = []
        updates: list[tuple[PriceListLine | PriceListBreak, Decimal]] = []
        for r in chosen:
            targets: list[tuple[PriceListLine | PriceListBreak, Decimal | None]] = [(r.line, None)]
            if data.include_breaks:
                targets += [(b, b.min_quantity) for b in breaks[r.line.id]]
            for target, min_quantity in targets:
                price = new(target.unit_price)
                updates.append((target, price))
                changes.append(
                    PriceChangeRead(
                        line_id=r.line.id,
                        product_id=r.line.product_id,
                        sku=r.sku,
                        break_min_quantity=min_quantity,
                        old_price=target.unit_price,
                        new_price=price,
                    )
                )
        negative = [c for c in changes if c.new_price < 0]
        if negative:
            raise UnprocessableError(
                copy.PRICE_LISTS["price_negative"].format(count=len(negative)),
                details={
                    "code": "price_negative",
                    "line_ids": sorted({str(c.line_id) for c in negative}),
                },
            )
        if not data.preview:
            before = await self._snapshot(pl.id)
            for target, price in updates:
                target.unit_price = price
            pl.version += 1
            pl.updated_by = self._ctx.actor_id
            await self._lists.flush()
            await self._lists.refresh(pl)
            diff = _line_changes(before, await self._snapshot(pl.id))
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=pl.id,
                summary=(
                    f"Bulk price change on {pl.ref}: {data.method.value} {data.value} "
                    f"on {len(chosen)} line(s)"
                ),
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="price_list.bulk_updated",
                subject_type=SUBJECT,
                subject_id=pl.id,
                payload={
                    "ref": pl.ref,
                    "method": data.method.value,
                    "value": str(data.value),
                    "lines": len(chosen),
                },
            )
        return BulkUpdateResult(
            applied=not data.preview, changes=changes, price_list=await self._summary(pl)
        )

    async def clone(self, list_id: uuid.UUID, data: PriceListClone) -> PriceListDetail:
        """PRL-04: a new draft list with the same lines (live products and packings only). Into
        another currency the prices convert at `exchange_rate`, rounded as asked."""
        source = await self._require(list_id)
        target = data.currency or source.currency
        if target != source.currency and data.exchange_rate is None:
            raise UnprocessableError(
                copy.PRICE_LISTS["rate_required"].format(source=source.currency, target=target),
                details={"code": "rate_required"},
            )
        if target == source.currency and data.exchange_rate is not None:
            raise UnprocessableError(
                copy.PRICE_LISTS["rate_not_needed"], details={"code": "rate_not_needed"}
            )
        rate = data.exchange_rate

        def price(value: Decimal) -> Decimal:
            if rate is None:
                return value
            return convert_price(value, rate, step=data.rounding.step, mode=data.rounding.mode)

        valid_from = data.valid_from if "valid_from" in data.model_fields_set else source.valid_from
        valid_to = data.valid_to if "valid_to" in data.model_fields_set else source.valid_to
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            raise UnprocessableError(
                "The list can't end before it starts.", details={"code": "validity_order"}
            )
        buyers = (await self._lists.buyers_of([source.id]))[source.id]
        pl = await self._lists.add(
            PriceList(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                ref=await self._numbering.next(PRICE_LIST_SERIES),
                name=data.name,
                status=PriceListStatus.DRAFT.value,
                currency=target,
                incoterm=source.incoterm,
                incoterm_place=source.incoterm_place,
                valid_from=valid_from,
                valid_to=valid_to,
                countries=list(source.countries),
                notes=source.notes,
                cloned_from_id=source.id,
            )
        )
        if data.copy_buyers:
            live = [b.id for b in buyers if b.archived_at is None]
            await self._lists.set_buyers(self._ctx.tenant_id, pl.id, live)
        lines = await self._lists.lines_of(source.id)
        packings = await self._lists.packings(
            [r.line.packing_id for r in lines if r.line.packing_id]
        )
        keep = [
            r
            for r in lines
            if not r.product_archived
            and (r.line.packing_id is None or packings[r.line.packing_id].archived_at is None)
        ]
        breaks = await self._lists.breaks_of([r.line.id for r in keep])
        copies: list[tuple[PriceListLine, list[PriceListBreak]]] = []
        for r in keep:
            row = PriceListLine(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                price_list_id=pl.id,
                product_id=r.line.product_id,
                packing_id=r.line.packing_id,
                unit=r.line.unit,
                moq=r.line.moq,
                unit_price=price(r.line.unit_price),
                position=r.line.position,
                notes=r.line.notes,
            )
            copies.append(
                (
                    row,
                    [
                        PriceListBreak(
                            tenant_id=self._ctx.tenant_id,
                            line_id=row.id,
                            min_quantity=b.min_quantity,
                            unit_price=price(b.unit_price),
                        )
                        for b in breaks[r.line.id]
                    ],
                )
            )
        await self._lists.add_lines(copies)
        await self._lists.refresh(pl)
        detail = await self._detail(pl)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=pl.id,
            summary=f"Cloned price list {source.ref} as {pl.ref} {pl.name}",
            changes=changes_between({}, _header_audit(detail), fields=set(_header_audit(detail))),
        )
        await self._events.append(
            self._ctx,
            type="price_list.cloned",
            subject_type=SUBJECT,
            subject_id=pl.id,
            payload={
                "ref": pl.ref,
                "from": source.ref,
                "currency": target,
                "exchange_rate": str(rate) if rate is not None else None,
                "lines": len(copies),
                "skipped": len(lines) - len(keep),
            },
        )
        return detail

    # ---------------------------------------------------------------- lookup

    async def lookup(self, query: PriceLookupQuery) -> PriceLookupRead:
        """QUO-02's price pre-fill: which list prices the product for this buyer, date and
        quantity, and why every other list doesn't (rules in `app.services.price_lookup`)."""
        product = (await self._lists.products([query.product_id])).get(query.product_id)
        if product is None:
            raise NotFoundError(copy.PRODUCT_CATALOG["product_not_found"])
        if product.archived_at is not None:
            raise ConflictError(
                copy.PRICE_LISTS["product_archived_lookup"], details={"code": "subject_archived"}
            )
        buyer: BuyerRef | None = None
        if query.buyer_id is not None:
            buyer = (await self._lists.parties([query.buyer_id])).get(query.buyer_id)
            if buyer is None:
                raise NotFoundError("Party not found.", context={"party_id": str(query.buyer_id)})
        unit = query.unit or product.unit
        on = query.on or clock.now().date()
        pairs = await self._lists.candidates_for(product.id)
        lists = {pl.id: pl for pl, _ in pairs}
        buyers = await self._lists.buyers_of(list(lists))
        breaks = await self._lists.breaks_of([line.id for _, line in pairs])
        converter = converter_for(
            product,
            (await self._units.for_products([product.id]))[product.id],
            with_custom_units(
                unit_facts(await self._reference.units()), await self._reference.custom_units()
            ),
        )
        lookup = LookupQuery(
            on=on,
            unit=unit,
            quantity=query.quantity,
            buyer_id=buyer.id if buyer else None,
            buyer_country=buyer.country if buyer else None,
            packing_id=query.packing_id,
            currency=query.currency,
            incoterm=query.incoterm.value if query.incoterm else None,
        )
        result = evaluate(
            lookup,
            [_facts(pl, buyers[pl.id]) for pl in lists.values()],
            [
                LineFacts(
                    id=line.id,
                    price_list_id=line.price_list_id,
                    packing_id=line.packing_id,
                    unit=line.unit,
                    moq=line.moq,
                    unit_price=line.unit_price,
                    breaks=tuple((b.min_quantity, b.unit_price) for b in breaks[line.id]),
                )
                for _, line in pairs
            ],
            converter.convert,
        )
        match = _match_read(result.match) if result.match is not None else None
        return PriceLookupRead(
            product_id=product.id,
            buyer_id=query.buyer_id,
            date=on,
            quantity=query.quantity,
            unit=unit,
            currency=query.currency,
            incoterm=lookup.incoterm,
            packing_id=query.packing_id,
            found=match is not None,
            match=match,
            explanation=_explain(result.match),
            candidates=[_candidate_read(c) for c in result.candidates],
        )

    # ---------------------------------------------------------------- helpers

    async def _require(
        self, list_id: uuid.UUID, *, lock: bool = False, write: bool = False
    ) -> PriceList:
        pl = await (self._lists.get_for_update(list_id) if lock else self._lists.get(list_id))
        if pl is None:
            raise NotFoundError(
                copy.PRICE_LISTS["not_found"], context={"price_list_id": str(list_id)}
            )
        if write:
            ensure_not_archived(pl.archived_at)
        return pl

    async def _check_buyers(self, buyer_ids: Sequence[uuid.UUID]) -> None:
        found = await self._lists.parties(buyer_ids)
        unknown = [str(b) for b in buyer_ids if b not in found]
        if unknown:
            raise UnprocessableError(
                copy.PRICE_LISTS["buyer_unknown"],
                details={"code": "buyer_unknown", "buyer_ids": unknown},
            )
        archived = [str(b.id) for b in found.values() if b.archived_at is not None]
        if archived:
            raise UnprocessableError(
                copy.PRICE_LISTS["buyer_archived"],
                details={"code": "buyer_archived", "buyer_ids": archived},
            )


def _read(pl: PriceList, buyers: Iterable[BuyerRef], line_count: int) -> PriceListRead:
    return PriceListRead(
        id=pl.id,
        ref=pl.ref,
        name=pl.name,
        status=PriceListStatus(pl.status),
        status_label=copy.PRICE_LIST_STATUS_LABELS[pl.status],
        currency=pl.currency,
        incoterm=pl.incoterm,
        incoterm_place=pl.incoterm_place,
        valid_from=pl.valid_from,
        valid_to=pl.valid_to,
        buyers=[BuyerRefRead(id=b.id, name=b.name, country=b.country) for b in buyers],
        countries=list(pl.countries),
        notes=pl.notes,
        cloned_from_id=pl.cloned_from_id,
        line_count=line_count,
        version=pl.version,
        created_at=pl.created_at,
        updated_at=pl.updated_at,
        archived_at=pl.archived_at,
    )


def _line_read(r: LineRow, breaks: Sequence[PriceListBreak]) -> PriceListLineRead:
    return PriceListLineRead(
        id=r.line.id,
        product_id=r.line.product_id,
        sku=r.sku,
        product_name=r.product_name,
        product_archived=r.product_archived,
        packing_id=r.line.packing_id,
        packing_name=r.packing_name,
        unit=r.line.unit,
        moq=r.line.moq,
        unit_price=r.line.unit_price,
        breaks=[
            PriceBreakRead(min_quantity=b.min_quantity, unit_price=b.unit_price) for b in breaks
        ],
        position=r.line.position,
        notes=r.line.notes,
    )


def _header_audit(read: PriceListRead) -> dict[str, Any]:
    data = read.model_dump(mode="json")
    keys = (
        "name",
        "status",
        "currency",
        "incoterm",
        "incoterm_place",
        "valid_from",
        "valid_to",
        "countries",
        "notes",
    )
    out = {k: data[k] for k in keys}
    out["buyers"] = sorted(str(b["id"]) for b in data["buyers"])
    return out


def _line_label(r: LineRow) -> str:
    packing = f"/{r.packing_name}" if r.packing_name else ""
    return f"{r.sku}{packing}/{r.line.unit}"


def _line_changes(
    before: Mapping[str, Mapping[str, Any]], after: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """`line.<label>` -> {from, to} for added, removed and changed lines (at most
    `MAX_LINE_CHANGES`; then `lines.more` says how many are left out)."""
    diff: dict[str, Any] = {}
    labels = sorted(set(before) | set(after))
    changed = [k for k in labels if before.get(k) != after.get(k)]
    for label in changed[:MAX_LINE_CHANGES]:
        diff[f"line.{label}"] = {"from": before.get(label), "to": after.get(label)}
    if len(changed) > MAX_LINE_CHANGES:
        diff["lines.more"] = {"from": None, "to": len(changed) - MAX_LINE_CHANGES}
    if len(before) != len(after):
        diff["lines.count"] = {"from": len(before), "to": len(after)}
    return diff


def _selected(r: LineRow, data: BulkUpdate) -> bool:
    if data.line_ids is not None and r.line.id not in set(data.line_ids):
        return False
    if data.product_ids is not None and r.line.product_id not in set(data.product_ids):
        return False
    return data.category is None or r.product_category == data.category.value


def _facts(pl: PriceList, buyers: Iterable[BuyerRef]) -> ListFacts:
    return ListFacts(
        id=pl.id,
        ref=pl.ref,
        name=pl.name,
        status=pl.status,
        currency=pl.currency,
        incoterm=pl.incoterm,
        incoterm_place=pl.incoterm_place,
        valid_from=pl.valid_from,
        valid_to=pl.valid_to,
        buyer_ids=frozenset(b.id for b in buyers),
        countries=frozenset(pl.countries),
        created_at=pl.created_at,
    )


def _source_ref(c: Candidate) -> str:
    text = f"{c.list.ref} {c.list.name}"
    if c.break_min_quantity is not None:
        text += f", from {c.break_min_quantity.normalize():f} {c.line.unit}"
    return text[:120]


def _match_read(c: Candidate) -> PriceMatchRead | None:
    if c.scope is None or c.unit_price is None:  # a match always has both
        return None
    return PriceMatchRead(
        price_list_id=c.list.id,
        price_list_ref=c.list.ref,
        price_list_name=c.list.name,
        scope=c.scope,
        currency=c.list.currency,
        incoterm=c.list.incoterm,
        incoterm_place=c.list.incoterm_place,
        valid_from=c.list.valid_from,
        valid_to=c.list.valid_to,
        line_id=c.line.id,
        packing_id=c.line.packing_id,
        unit=c.line.unit,
        moq=c.line.moq,
        unit_price=c.unit_price,
        break_min_quantity=c.break_min_quantity,
        quantity_in_line_unit=c.quantity_in_line_unit,
        unit_price_per_asked_unit=c.unit_price_per_asked_unit,
        source_ref=_source_ref(c),
    )


def _candidate_read(c: Candidate) -> PriceCandidateRead:
    return PriceCandidateRead(
        price_list_id=c.list.id,
        price_list_ref=c.list.ref,
        price_list_name=c.list.name,
        line_id=c.line.id,
        scope=c.scope,
        outcome=c.outcome,
        outcome_label=copy.PRICE_CANDIDATE_LABELS[c.outcome.value],
        unit=c.line.unit,
        unit_price=c.unit_price if c.outcome in _PRICED else None,
    )


_PRICED = frozenset({CandidateOutcome.MATCHED, CandidateOutcome.OUTRANKED})


def _validity(start: date | None, end: date | None) -> str:
    if start is None and end is None:
        return copy.PRICE_LISTS["validity_open"]
    return f"{start.isoformat() if start else '…'} to {end.isoformat() if end else '…'}"


def _explain(c: Candidate | None) -> str:
    if c is None or c.unit_price is None or c.scope is None:
        return copy.PRICE_LISTS["explain_none"]
    break_text = ""
    if c.break_min_quantity is not None:
        break_text = copy.PRICE_LISTS["explain_break"].format(
            quantity=f"{c.break_min_quantity.normalize():f}", unit=c.line.unit
        )
    return copy.PRICE_LISTS["explain_match"].format(
        ref=c.list.ref,
        name=c.list.name,
        scope_label=copy.PRICE_SCOPE_LABELS[c.scope.value],
        currency=c.list.currency,
        incoterm=f" {c.list.incoterm}" if c.list.incoterm else "",
        validity=_validity(c.list.valid_from, c.list.valid_to),
        price=f"{c.unit_price.normalize():f}",
        unit=c.line.unit,
        break_text=break_text,
    )
