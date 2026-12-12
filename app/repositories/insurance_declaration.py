"""Data access for insurance declarations (ADR 0354, "Declarations"). Tenant-scoped by RLS; a
member limited to some legal entities sees only declarations of shipments in them (the model is
entity-scoped, ADR 0130). The list is keyset-paginated, newest first."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.core import copy
from app.core.exceptions import ConflictError
from app.models.insurance import InsurancePolicy
from app.models.insurance_declaration import InsuranceDeclaration, InsuranceDeclarationStatus
from app.models.party import Party
from app.models.shipment import Shipment, ShipmentLine
from app.models.user import User
from app.repositories.base import BaseRepository
from app.repositories.insurance import InsurancePolicyRepository, PolicyUsage

_LIVE = (
    InsuranceDeclaration.status != InsuranceDeclarationStatus.CANCELLED.value,
    InsuranceDeclaration.archived_at.is_(None),
)


@dataclass(frozen=True)
class ShipmentFacts:
    """What a declaration is filled in from when the person leaves a field empty."""

    id: uuid.UUID
    entity_id: uuid.UUID
    ref: str
    buyer: str
    pol: str | None
    place_of_receipt: str | None
    pod: str | None
    place_of_delivery: str | None
    destination_country: str
    origin_country: str | None
    goods: str


def _taken(exc: IntegrityError) -> Exception:
    """A concurrent create took the shipment between the service's check and the write."""
    if "uq_insurance_declarations_shipment_live" not in str(exc.orig):
        return exc
    return ConflictError(
        copy.INSURANCE_DECLARATIONS["declaration_exists_race"],
        details={"code": "declaration_exists"},
    )


class InsuranceDeclarationRepository(BaseRepository[InsuranceDeclaration]):
    model = InsuranceDeclaration

    async def add(self, obj: InsuranceDeclaration) -> InsuranceDeclaration:
        try:
            return await super().add(obj)
        except IntegrityError as exc:
            raise _taken(exc) from exc

    async def flush(self) -> None:
        try:
            await super().flush()
        except IntegrityError as exc:
            raise _taken(exc) from exc

    async def get_one(
        self, declaration_id: uuid.UUID, *, lock: bool = False
    ) -> InsuranceDeclaration | None:
        stmt = select(InsuranceDeclaration).where(InsuranceDeclaration.id == declaration_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_for_shipment(self, shipment_id: uuid.UUID) -> InsuranceDeclaration | None:
        stmt = select(InsuranceDeclaration).where(
            InsuranceDeclaration.shipment_id == shipment_id, *_LIVE
        )
        return (await self.db.execute(stmt)).scalars().first()

    async def search(
        self,
        *,
        q: str | None,
        policy_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        status: InsuranceDeclarationStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[InsuranceDeclaration], str | None]:
        stmt = select(InsuranceDeclaration).where(InsuranceDeclaration.archived_at.is_(None))
        if policy_id is not None:
            stmt = stmt.where(InsuranceDeclaration.policy_id == policy_id)
        if shipment_id is not None:
            stmt = stmt.where(InsuranceDeclaration.shipment_id == shipment_id)
        if status is not None:
            stmt = stmt.where(InsuranceDeclaration.status == status.value)
        if q and q.strip():
            escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            stmt = stmt.where(
                or_(
                    InsuranceDeclaration.ref.ilike(pattern, escape="\\"),
                    InsuranceDeclaration.buyer_name.ilike(pattern, escape="\\"),
                    InsuranceDeclaration.certificate_no.ilike(pattern, escape="\\"),
                )
            )
        return await self.page(
            stmt,
            sort=[InsuranceDeclaration.created_at, InsuranceDeclaration.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- lookups for reads

    async def policies(
        self, ids: Sequence[uuid.UUID], *, lock: bool = False
    ) -> dict[uuid.UUID, InsurancePolicy]:
        if not ids:
            return {}
        stmt = select(InsurancePolicy).where(InsurancePolicy.id.in_(set(ids)))
        if lock:
            stmt = stmt.with_for_update()
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}

    async def usage(self, policy_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PolicyUsage]:
        """Declared totals per policy, the policy repository's own sum."""
        return await InsurancePolicyRepository(self.db).usage(policy_ids)

    async def shipment_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(Shipment.id.in_(set(ids)))
        return {sid: ref for sid, ref in (await self.db.execute(stmt)).all()}

    async def user_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(User.id, User.full_name).where(User.id.in_(set(ids)))
        return {uid: name for uid, name in (await self.db.execute(stmt)).all()}

    async def shipment_facts(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        """The live shipment (a restricted member's entity filter applies), its buyer and goods."""
        shipment = (
            await self.db.execute(
                select(Shipment).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
            )
        ).scalar_one_or_none()
        if shipment is None:
            return None
        party = (
            await self.db.execute(select(Party).where(Party.id == shipment.customer_id))
        ).scalar_one_or_none()
        buyer = (party.display_name or party.legal_name) if party is not None else ""
        lines = (
            await self.db.execute(
                select(ShipmentLine.description)
                .where(ShipmentLine.shipment_id == shipment.id)
                .order_by(ShipmentLine.line_no)
            )
        ).scalars()
        return ShipmentFacts(
            id=shipment.id,
            entity_id=shipment.entity_id,
            ref=shipment.ref,
            buyer=buyer,
            pol=shipment.pol,
            place_of_receipt=shipment.place_of_receipt,
            pod=shipment.pod,
            place_of_delivery=shipment.place_of_delivery,
            destination_country=shipment.destination_country,
            origin_country=shipment.origin_country,
            goods="; ".join(dict.fromkeys(d.strip() for d in lines if d and d.strip())),
        )
