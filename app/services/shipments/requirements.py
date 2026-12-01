"""Required documents per shipment (ADR 0041): the rule-pack engine's answer, materialised.

`RequirementSync` is used only by `ShipmentCoordinator` (the table is part of the shipment
aggregate). It recomputes the rows deterministically from the shipment facts whenever they may
have changed, and derives each row's status from the shipment's current documents:

    no document / not started / requested / rejected  -> missing
    draft                                              -> received
    in review / discrepancy                            -> in_review
    approved / issued / submitted / accepted           -> approved
    waived by a person (with a reason)                 -> waived (whatever the documents say)

Statuses are always computed from the documents when read (no write on read paths); the stored
status is refreshed whenever the coordinator applies a proposal.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.constants import ProductCategory, TradeDirection
from app.core.document_constants import DocumentStatus
from app.core.rules_constants import (
    STAGE_ORDER,
    PackingMaterial,
    PaymentMethod,
    ProductFlag,
    RequirementLevel,
    RequirementStage,
    TransportMode,
)
from app.core.shipment_constants import REQUIREMENT_DONE, RequiredDocStatus
from app.core.tenancy import TenantContext
from app.models.shipment import Shipment
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.shipment import ShipmentRepositories
from app.repositories.shipment_requirement import CargoFact, DocumentFact
from app.rules.requirements import RequiredDocument, required_documents
from app.rules.requirements import ShipmentFacts as RuleFacts
from app.services.rule_pack_service import RulePackService

# Facts the rules read; a change to any of these recomputes the requirements.
FACT_FIELDS = frozenset(
    {
        "trade_direction",
        "origin_country",
        "destination_country",
        "mode",
        "incoterm",
        "payment_method",
        "lc_id",
        "packing_material",
    }
)

# Documents that must be approved or waived before the customs declaration is filed (the
# regulatory track's `filed` guard, ADR 0071; before tracks: the docs -> customs guard).
DOCS_GUARD_STAGES = frozenset(
    {RequirementStage.PLANNING, RequirementStage.BOOKING, RequirementStage.DOCS}
)

_DOC_STATUS: dict[str, RequiredDocStatus] = {
    DocumentStatus.NOT_STARTED: RequiredDocStatus.MISSING,
    DocumentStatus.REQUESTED: RequiredDocStatus.MISSING,
    DocumentStatus.REJECTED: RequiredDocStatus.MISSING,
    DocumentStatus.DRAFT: RequiredDocStatus.RECEIVED,
    DocumentStatus.IN_REVIEW: RequiredDocStatus.IN_REVIEW,
    DocumentStatus.DISCREPANCY: RequiredDocStatus.IN_REVIEW,
    DocumentStatus.APPROVED: RequiredDocStatus.APPROVED,
    DocumentStatus.ISSUED: RequiredDocStatus.APPROVED,
    DocumentStatus.SUBMITTED: RequiredDocStatus.APPROVED,
    DocumentStatus.ACCEPTED: RequiredDocStatus.APPROVED,
}
_RANK = {
    RequiredDocStatus.MISSING: 0,
    RequiredDocStatus.RECEIVED: 1,
    RequiredDocStatus.IN_REVIEW: 2,
    RequiredDocStatus.APPROVED: 3,
}

# Shipment enums -> rule-engine enums (the engine has its own, ADR 0032).
_PAYMENT = {"cad": PaymentMethod.DP}
_PACKING = {"wood_ispm15": PackingMaterial.WOOD, "non_wood": PackingMaterial.NON_WOOD}
_PACKING_MIXED = {"mixed": PackingMaterial.MIXED}
UNKNOWN_COUNTRY = "ZZ"


def document_status(
    code: str, documents: Iterable[DocumentFact]
) -> tuple[RequiredDocStatus, uuid.UUID | None]:
    """The best status among the current documents of this type (ties: the newest)."""
    best: tuple[int, datetime, DocumentFact] | None = None
    for doc in documents:
        if doc.document_type_code != code:
            continue
        status = _DOC_STATUS.get(doc.status, RequiredDocStatus.MISSING)
        key = (_RANK[status], doc.created_at, doc)
        if best is None or key[:2] > best[:2]:
            best = key
    if best is None:
        return RequiredDocStatus.MISSING, None
    status = _DOC_STATUS.get(best[2].status, RequiredDocStatus.MISSING)
    return status, best[2].id


def live_status(
    row: ShipmentDocRequirement, documents: Sequence[DocumentFact]
) -> tuple[RequiredDocStatus, uuid.UUID | None]:
    status, document_id = document_status(row.document_type_code, documents)
    if row.waived_reason is not None:
        return RequiredDocStatus.WAIVED, document_id
    return status, document_id


def rule_facts(s: Shipment, cargo: Sequence[CargoFact], tenant_country: str | None) -> RuleFacts:
    """What the rule engine sees of a shipment. Pure and deterministic."""
    direction = TradeDirection(s.trade_direction)
    origin = s.origin_country
    if origin is None:
        # Our own country is the origin of an export; an import's origin must be stated.
        origin = tenant_country if direction is TradeDirection.EXPORT else None
    payment = _PAYMENT.get(s.payment_method)
    if payment is None and s.payment_method in PaymentMethod.__members__.values():
        payment = PaymentMethod(s.payment_method)
    packing = _PACKING.get(s.packing_material or "") or _PACKING_MIXED.get(s.packing_material or "")
    hs_codes = sorted({re.sub(r"[\s.\-]", "", c.hs_code) for c in cargo if c.hs_code})
    categories = sorted(
        {
            ProductCategory(c.product_category)
            for c in cargo
            if c.product_category is not None
            and c.product_category in ProductCategory.__members__.values()
        }
    )
    flags: set[ProductFlag] = set()
    for c in cargo:
        if c.product_is_dg:
            flags.add(ProductFlag.DANGEROUS_GOODS)
        flags.update(
            ProductFlag(f) for f in c.product_flags if f in ProductFlag.__members__.values()
        )
    return RuleFacts(
        trade_direction=direction,
        origin_country=(origin or UNKNOWN_COUNTRY).upper(),
        destination_country=s.destination_country.upper(),
        transport_mode=TransportMode(s.mode),
        incoterm=s.incoterm,
        payment_method=payment,
        lc_present=True if s.lc_id is not None else None,
        hs_codes=hs_codes,
        product_categories=categories,
        product_flags=sorted(flags),
        packing_materials=[packing] if packing else [],
    )


@dataclass(frozen=True)
class DocumentFacts:
    """What the documents track and the regulatory guards read (ADR 0071)."""

    # Required documents, and those with a file on the shipment or a waiver.
    required: int = 0
    started: int = 0
    # Mandatory documents not approved or waived: all of them, and those due before customs.
    outstanding: tuple[str, ...] = ()
    pre_shipment: tuple[str, ...] = ()


@dataclass(frozen=True)
class SyncResult:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)

    def as_payload(self) -> dict[str, Any]:
        return {"added": list(self.added), "removed": list(self.removed)}


def _reasons(doc: RequiredDocument) -> list[dict[str, Any]]:
    return [hit.model_dump(mode="json") for hit in doc.reasons]


class RequirementSync:
    def __init__(self, ctx: TenantContext, repos: ShipmentRepositories) -> None:
        self._ctx = ctx
        self._r = repos

    def _packs(self) -> RulePackService:
        r = self._r
        return RulePackService(
            self._ctx,
            r.rule_packs,
            r.rule_pack_versions,
            r.requirement_rules,
            r.document_dependencies,
            r.rule_suggestions,
            r.audit,
            r.events,
        )

    async def recompute(self, s: Shipment, *, now: datetime) -> SyncResult:
        """Materialise what the rules require now; keep rows that dropped out (not required)."""
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        facts = rule_facts(
            s, await self._r.requirements.cargo(s.id), tenant.country if tenant else None
        )
        source, snapshots = await self._packs().snapshots()
        wanted = {d.document_type_code: d for d in required_documents(facts, snapshots)}
        documents = await self._r.requirements.current_documents(s.id)
        existing = {r.document_type_code: r for r in await self._r.requirements.for_shipment(s.id)}
        added: list[str] = []
        removed: list[str] = []
        for code, doc in wanted.items():
            row = existing.get(code)
            values: dict[str, Any] = {
                "name": doc.name,
                "provider": doc.provider.value,
                "needed_by_stage": doc.needed_by_stage.value,
                "level": doc.level.value,
                "lead_time_days": doc.lead_time_days,
                "reasons": _reasons(doc),
                "notes": list(doc.notes),
                "sources": list(doc.sources),
                "depends_on": [d.model_dump(mode="json") for d in doc.depends_on],
                "rules_source": source,
                "computed_at": now,
            }
            if row is None:
                row = await self._r.requirements.add(
                    ShipmentDocRequirement(
                        tenant_id=self._ctx.tenant_id,
                        shipment_id=s.id,
                        document_type_code=code,
                        is_required=True,
                        **values,
                    )
                )
                added.append(code)
            else:
                for key, value in values.items():
                    setattr(row, key, value)
                if not row.is_required:
                    row.is_required = True
                    added.append(code)
            self._apply_status(row, documents)
        for code, row in existing.items():
            if code not in wanted and row.is_required:
                row.is_required = False
                row.computed_at = now
                removed.append(code)
        await self._r.requirements.flush()
        return SyncResult(tuple(sorted(added)), tuple(sorted(removed)))

    async def ensure(self, s: Shipment, *, now: datetime) -> None:
        """Compute once for shipments created before requirements were materialised."""
        if await self._r.requirements.count_for_shipment(s.id) == 0:
            await self.recompute(s, now=now)

    async def refresh_statuses(self, s: Shipment) -> bool:
        """Store the live statuses; True when any changed."""
        documents = await self._r.requirements.current_documents(s.id)
        changed = False
        for row in await self._r.requirements.for_shipment(s.id):
            changed |= self._apply_status(row, documents)
        await self._r.requirements.flush()
        return changed

    @staticmethod
    def _apply_status(row: ShipmentDocRequirement, documents: Sequence[DocumentFact]) -> bool:
        status, document_id = live_status(row, documents)
        changed = False
        if row.status != status.value:
            row.status = status.value
            changed = True
        if row.current_document_id != document_id:
            row.current_document_id = document_id
            changed = True
        return changed

    async def outstanding(self, shipment_id: uuid.UUID) -> tuple[str, ...]:
        """Mandatory documents due before customs that aren't approved or waived (live,
        read-only): what blocks filing the declaration."""
        return (await self.document_facts(shipment_id)).pre_shipment

    async def document_facts(self, shipment_id: uuid.UUID) -> DocumentFacts:
        """Live (read-only) document facts for the status tracks."""
        documents = await self._r.requirements.current_documents(shipment_id)
        rows = await self._r.requirements.for_shipment(shipment_id, only_required=True)
        started = 0
        outstanding: list[tuple[int, str]] = []
        for row in rows:
            status, _ = live_status(row, documents)
            if status is not RequiredDocStatus.MISSING:
                started += 1
            if row.level == RequirementLevel.MANDATORY.value and status not in REQUIREMENT_DONE:
                stage = RequirementStage(row.needed_by_stage)
                outstanding.append((STAGE_ORDER.index(stage), row.document_type_code))
        ordered = sorted(outstanding)
        return DocumentFacts(
            required=len(rows),
            started=started,
            outstanding=tuple(code for _, code in ordered),
            pre_shipment=tuple(code for i, code in ordered if STAGE_ORDER[i] in DOCS_GUARD_STAGES),
        )
