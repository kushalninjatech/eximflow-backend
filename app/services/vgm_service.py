"""VGM per container (SHP-12, ADR 0091; SOLAS VI/2, IMO MSC.1/Circ.1475).

Validates and computes the declaration (method 1 or 2, `app/services/shipments/vgm.py`), drafts
the container's VGM declaration document through compose (one document lineage per container),
then records the declaration on the container through `ShipmentCoordinator`, all under the
shipment's row lock in the request's transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from app.core import clock, copy
from app.core.compose_constants import ComposeDocType
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.repositories.shipment import ShipmentRepositories
from app.schemas.compose import GenerateRequest
from app.schemas.shipment import VgmDeclarationRead
from app.schemas.shipment_execution import VgmDeclarationResult, VgmDeclare
from app.services.compose.context import VgmSnap
from app.services.compose_service import ComposeService, ContainerScope
from app.services.shipments import vgm
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import VgmDeclared, VgmFacts
from app.services.subject_access import ensure_not_archived
from app.validators.units import convert

type Versioned[T] = tuple[T, int]
# Times a person reports as having happened can't be in the future (clock skew allowed).
TOLERANCE = timedelta(hours=1)


class VgmService:
    def __init__(
        self,
        repos: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
        compose: ComposeService,
    ) -> None:
        self._r = repos
        self._coordinator = coordinator
        self._compose = compose

    async def declare(
        self,
        shipment_id: uuid.UUID,
        container_id: uuid.UUID,
        data: VgmDeclare,
        *,
        expected_version: int | None,
    ) -> Versioned[VgmDeclarationResult]:
        s = await self._coordinator.lock(shipment_id, expected_version=expected_version)
        container = await self._r.containers.get_for_shipment(s.id, container_id)
        if container is None:
            raise NotFoundError(copy.SHIPMENT["container_not_found"])
        ensure_not_archived(container.archived_at)
        if container.container_number is None:
            raise ConflictError(
                copy.EXECUTION["vgm_no_number"], details={"code": "container_number_required"}
            )
        now = clock.now()
        for name in ("weighed_at", "signed_at", "submitted_at"):
            at: datetime | None = getattr(data, name)
            if at is not None and at > now + TOLERANCE:
                raise BadRequestError(
                    copy.EXECUTION["milestone_actual_future"], details={"field": name}
                )
        unit = data.mass_unit.value
        contents = await self._r.contents.for_containers([container.id])
        gross: Decimal | None = None
        if contents and all(c.gross_weight is not None and c.weight_unit for c in contents):
            gross = sum(
                (
                    convert(c.gross_weight, c.weight_unit, unit)
                    for c in contents
                    if c.gross_weight is not None and c.weight_unit is not None
                ),
                Decimal(0),
            ).quantize(Decimal("0.0001"))
        try:
            result = vgm.compute(
                vgm.VgmInput(
                    method=data.method,
                    unit=unit,
                    verified_gross_mass=data.verified_gross_mass,
                    tare_mass=data.tare_mass,
                    cargo_mass=data.cargo_mass,
                    packing_mass=data.packing_mass,
                    max_gross_mass=data.max_gross_mass,
                    container_tare=vgm.in_unit(container.tare_weight, container.weight_unit, unit),
                    contents_gross=gross,
                )
            )
        except vgm.VgmError as exc:
            raise UnprocessableError(exc.message, details={"code": exc.code, **exc.data}) from exc
        signed_at = data.signed_at or now
        current = await self._r.vgm.current_for(container.id)
        generated = await self._compose.generate(
            GenerateRequest(type=ComposeDocType.VGM, shipment_id=s.id, doc_date=now.date()),
            container=ContainerScope(
                container_id=container.id,
                vgm=VgmSnap(
                    container_number=container.container_number,
                    size_type=container.size_type,
                    seals=list(container.seal_numbers),
                    method=data.method.value,
                    verified_gross_mass=result.verified_gross_mass,
                    mass_unit=unit,
                    tare_mass=result.tare_mass,
                    cargo_mass=result.cargo_mass,
                    packing_mass=result.packing_mass,
                    max_gross_mass=data.max_gross_mass,
                    weighed_at=data.weighed_at,
                    weighing_place=data.weighing_place,
                    weighing_reference=data.weighing_reference,
                    method_approval_reference=data.method_approval_reference,
                    signatory_name=data.signatory.name,
                    signatory_position=data.signatory.position,
                    signed_at=signed_at,
                ),
                previous_document_id=current.document_id if current else None,
                doc_number=current.doc_number if current else None,
            ),
        )
        applied = await self._coordinator.apply(
            s.id,
            VgmDeclared(
                container_id=container.id,
                declaration=VgmFacts(
                    method=data.method,
                    mass_unit=data.mass_unit,
                    verified_gross_mass=result.verified_gross_mass,
                    tare_mass=result.tare_mass,
                    cargo_mass=result.cargo_mass,
                    packing_mass=result.packing_mass,
                    max_gross_mass=data.max_gross_mass,
                    weighed_at=data.weighed_at,
                    weighing_place=data.weighing_place,
                    weighing_reference=data.weighing_reference,
                    method_approval_reference=data.method_approval_reference,
                    signatory_name=data.signatory.name,
                    signatory_position=data.signatory.position,
                    signed_at=signed_at,
                    submitted_at=data.submitted_at,
                    doc_number=generated.doc_number,
                    document_id=generated.document_id,
                    generated_document_id=generated.id,
                ),
            ),
        )
        row = await self._r.vgm.current_for(container.id)
        assert row is not None
        return (
            VgmDeclarationResult(
                declaration=VgmDeclarationRead.model_validate(row),
                expected_gross_mass=result.expected_gross_mass,
                difference=result.difference,
                generated_document_id=generated.id,
                document_id=generated.document_id,
                approval_id=generated.approval_id,
            ),
            applied.shipment.version,
        )
