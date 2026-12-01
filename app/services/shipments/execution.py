"""Shipment execution (C2) proposals, applied by `ShipmentCoordinator` (ADRs 0090-0093).

A mixin of the coordinator: every handler runs under the shipment's row lock inside `apply`, and
returns an `Outcome` (one version, one audit entry, one event per proposal, ADR 0021). Roll-overs,
booking cancellation, container archive and cargo re-allocation, milestone edits with revision
history, manual requirements, VGM declarations, the packing list and transport documents.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.core import copy
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    UnprocessableError,
)
from app.core.execution_constants import (
    PackingListStatus,
    TransportDocumentLevel,
    TransportDocumentStatus,
    TransportDocumentType,
)
from app.core.shipment_constants import (
    BookingStatus,
    CutoffKind,
    MilestoneCode,
    MilestoneSource,
    OpsState,
    RequiredDocStatus,
    Track,
    VgmMethod,
)
from app.core.shipment_status import at_least
from app.core.tenancy import TenantContext
from app.models.shipment import Booking, Container, Milestone, Shipment
from app.models.shipment_execution import (
    BookingRollover,
    MilestoneRevision,
    PackingList,
    PackingListPackage,
    TransportDocument,
    VgmDeclaration,
)
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.shipment import ShipmentRepositories
from app.services.shipments import packing
from app.services.shipments.outcome import Outcome, iso, jsonable, unchanged
from app.services.shipments.proposals import (
    BookingCancelled,
    BookingRolledOver,
    ContainerArchived,
    ContainerContentRemoved,
    ContainerContentUpdated,
    MilestoneRemoved,
    MilestoneUpdated,
    PackingListFinalized,
    PackingListSaved,
    RequirementAdded,
    RequirementUpdated,
    TransportDocumentDraftApproved,
    TransportDocumentIssued,
    TransportDocumentRecorded,
    TransportDocumentReleased,
    TransportDocumentUpdated,
    VgmDeclared,
)
from app.services.shipments.requirements import MANUAL_SOURCE, RequirementSync
from app.services.shipments.vgm import in_unit
from app.validators.units import convert

if TYPE_CHECKING:
    from app.services.shipments.proposals import ShipmentProposal

M = MilestoneCode
E = copy.EXECUTION
# A time reported as "actual" can't be further in the future than this (clock skew).
ACTUAL_TOLERANCE = timedelta(hours=1)
# Weights allocated to containers may exceed the line by rounding only.
WEIGHT_SLACK = Decimal("0.001")
ROLL_BLOCKED_STATUSES = frozenset(
    {BookingStatus.CANCELLED.value, BookingStatus.REJECTED.value, BookingStatus.COMPLETED.value}
)
ISSUED = frozenset({TransportDocumentStatus.ISSUED.value, TransportDocumentStatus.RELEASED.value})
# What can still change on an issued transport document.
AFTER_ISSUE_FIELDS = frozenset({"notes", "document_id"})
# Changes that don't touch what the carrier prints (an approved draft stays approved).
NON_CONTENT_FIELDS = frozenset({"notes", "amendment_notes", "document_id"})


def _conflict(key: str, code: str, **details: Any) -> ConflictError:
    return ConflictError(E[key], details={"code": code, **details})


class ExecutionHandlers:
    """Mixed into `ShipmentCoordinator`; uses its repositories and reference checks."""

    _ctx: TenantContext
    _r: ShipmentRepositories
    requirements: RequirementSync

    if TYPE_CHECKING:

        async def _booking(self, s: Shipment, booking_id: uuid.UUID) -> Booking: ...

        async def _check_parties(self, *ids: Any) -> None: ...

        async def _require_member(self, user_id: uuid.UUID) -> None: ...

        @staticmethod
        def _copy_dates(s: Shipment, booking: Booking) -> None: ...

    async def _execute(self, s: Shipment, p: ShipmentProposal, *, now: datetime) -> Outcome:
        match p:
            case BookingRolledOver():
                return await self._roll_over(s, p, now=now)
            case BookingCancelled():
                return await self._cancel_booking(s, p, now=now)
            case ContainerArchived():
                return await self._archive_container(s, p, now=now)
            case ContainerContentUpdated():
                return await self._update_content(s, p)
            case ContainerContentRemoved():
                return await self._remove_content(s, p)
            case MilestoneUpdated():
                return await self._update_milestone(s, p, now=now)
            case MilestoneRemoved():
                return await self._remove_milestone(s, p)
            case RequirementAdded():
                return await self._add_requirement(s, p, now=now)
            case RequirementUpdated():
                return await self._update_requirement(s, p, now=now)
            case VgmDeclared():
                return await self._declare_vgm(s, p, now=now)
            case PackingListSaved():
                return await self._save_packing_list(s, p)
            case PackingListFinalized():
                return await self._finalize_packing_list(s, p, now=now)
            case TransportDocumentRecorded():
                return await self._record_transport(s, p, now=now)
            case TransportDocumentUpdated():
                return await self._update_transport(s, p)
            case TransportDocumentDraftApproved():
                return await self._approve_transport_draft(s, p, now=now)
            case TransportDocumentIssued():
                return await self._issue_transport(s, p, now=now)
            case TransportDocumentReleased():
                return await self._release_transport(s, p, now=now)
            case _:  # pragma: no cover - the coordinator routes only these here
                raise BadRequestError("Unknown proposal.")

    # ================================================================ bookings

    async def _roll_over(self, s: Shipment, p: BookingRolledOver, *, now: datetime) -> Outcome:
        booking = await self._booking(s, p.booking_id)
        if not booking.is_current:
            raise _conflict("booking_not_current", "booking_not_current")
        if booking.status in ROLL_BLOCKED_STATUSES:
            raise _conflict("booking_dead", "booking_dead", status=booking.status)
        if at_least(Track.OPS, OpsState(s.ops_state), OpsState.SAILED):
            raise _conflict("already_sailed", "already_sailed")
        r = p.rollover
        if (r.vessel_name, r.voyage_no, r.etd) == (
            booking.vessel_name,
            booking.voyage_no,
            booking.etd,
        ):
            raise UnprocessableError(
                E["rollover_unchanged"], details={"code": "rollover_unchanged"}
            )
        delta = r.etd - booking.etd if booking.etd is not None else None
        given = r.cutoffs()
        before: dict[str, str] = {}
        after: dict[str, str] = {}
        for kind in CutoffKind:
            column = f"{kind.value}_cutoff"
            old: datetime | None = getattr(booking, column)
            new = given.get(column, old)
            if column not in given and r.shift_cutoffs and old is not None and delta is not None:
                new = old + delta
            if old is not None:
                before[kind.value] = old.isoformat()
            if new is not None:
                after[kind.value] = new.isoformat()
            setattr(booking, column, new)
        eta = r.eta
        if eta is None and booking.eta is not None and delta is not None:
            eta = booking.eta + delta
        await self._r.rollovers.add(
            BookingRollover(
                tenant_id=self._ctx.tenant_id,
                shipment_id=s.id,
                booking_id=booking.id,
                from_vessel_name=booking.vessel_name,
                from_voyage_no=booking.voyage_no,
                from_etd=booking.etd,
                from_eta=booking.eta,
                to_vessel_name=r.vessel_name,
                to_voyage_no=r.voyage_no,
                to_etd=r.etd,
                to_eta=eta,
                cutoffs_before=before,
                cutoffs_after=after,
                reason=r.reason,
                rolled_at=now,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        changes = {
            "booking.vessel_name": {"from": booking.vessel_name, "to": r.vessel_name},
            "booking.voyage_no": {"from": booking.voyage_no, "to": r.voyage_no},
            "booking.etd": {"from": iso(booking.etd), "to": iso(r.etd)},
        }
        if booking.vessel_name != r.vessel_name or r.vessel_imo is not None:
            booking.vessel_imo = r.vessel_imo
        booking.vessel_name, booking.voyage_no, booking.etd = r.vessel_name, r.voyage_no, r.etd
        if eta is not None:
            booking.eta = eta
        booking.updated_by = self._ctx.actor_id
        await self._r.bookings.flush()
        self._copy_dates(s, booking)
        remark = copy.ROLLOVER["remark"].format(
            vessel=r.vessel_name, voyage=r.voyage_no, reason=r.reason
        )[:500]
        await self._follow_schedule(s, M.SAILED, r.etd, remark, now=now)
        if eta is not None:
            await self._follow_schedule(s, M.ARRIVED, eta, remark, now=now)
        if s.baseline_eta is not None and s.eta is not None:
            hours = (s.eta - s.baseline_eta).total_seconds() / 3600
            s.tracking_delay_hours = max(0, math.ceil(hours))
        return Outcome(
            event="shipment.booking_rolled_over",
            payload={
                "booking_id": str(booking.id),
                "booking_number": booking.booking_number,
                "vessel_name": r.vessel_name,
                "voyage_no": r.voyage_no,
                "etd": r.etd.isoformat(),
                "eta": iso(eta),
                "reason": r.reason,
                "cutoffs": after,
            },
            changes={**changes, "booking.cutoffs": {"from": before, "to": after}},
            subject_id=booking.id,
        )

    async def _follow_schedule(
        self, s: Shipment, code: MilestoneCode, at: datetime, remark: str, *, now: datetime
    ) -> None:
        """A planned (not yet actual) milestone moves with a new sailing, keeping a revision."""
        row = await self._r.milestones.get_by_code(s.id, code.value)
        if row is None or row.actual_at is not None or row.planned_at == at:
            return
        before = row.planned_at
        row.planned_at = at
        await self._r.milestones.flush()
        await self._revise(
            s, row, (before, None), remark=remark, source=MilestoneSource.SYSTEM, now=now
        )

    async def _cancel_booking(self, s: Shipment, p: BookingCancelled, *, now: datetime) -> Outcome:
        booking = await self._booking(s, p.booking_id)
        if booking.status == BookingStatus.CANCELLED.value:
            raise _conflict("booking_already_cancelled", "booking_cancelled")
        before = booking.status
        booking.status = BookingStatus.CANCELLED.value
        booking.cancel_reason = p.reason
        booking.cancelled_at = now
        was_current = booking.is_current
        booking.is_current = False
        booking.updated_by = self._ctx.actor_id
        await self._r.bookings.flush()
        return Outcome(
            event="shipment.booking_cancelled",
            payload={
                "booking_id": str(booking.id),
                "booking_number": booking.booking_number,
                "reason": p.reason,
                "was_current": was_current,
            },
            changes={"booking_status": {"from": before, "to": BookingStatus.CANCELLED.value}},
            subject_id=booking.id,
        )

    # ================================================================ containers

    async def _container(self, s: Shipment, container_id: uuid.UUID) -> Container:
        row = await self._r.containers.get_for_shipment(s.id, container_id)
        if row is None:
            raise NotFoundError(copy.SHIPMENT["container_not_found"])
        return row

    async def _live_container(self, s: Shipment, container_id: uuid.UUID) -> Container:
        row = await self._container(s, container_id)
        if row.archived_at is not None:
            raise _conflict("container_archived", "subject_archived")
        return row

    async def _archive_container(
        self, s: Shipment, p: ContainerArchived, *, now: datetime
    ) -> Outcome:
        row = await self._live_container(s, p.container_id)
        dependents: list[dict[str, Any]] = []
        contents = await self._r.contents.count_for_container(row.id)
        if contents:
            dependents.append(_dependent("container_content", contents))
        packages = await self._r.packages.count_for_container(row.id)
        if packages:
            dependents.append(_dependent("packing_list_package", packages))
        vgm = await self._r.vgm.current_for(row.id)
        if vgm is not None and vgm.submitted_at is not None:
            dependents.append(_dependent("vgm_declaration", 1, [vgm.doc_number or ""]))
        if dependents:
            raise ConflictError(
                E["container_has_dependents"],
                details={"code": "has_dependents", "dependents": dependents},
            )
        if vgm is not None:
            # Declared but never sent: it goes with the container.
            vgm.is_current = False
            vgm.superseded_at = now
        row.archived_at = now
        await self._r.containers.flush()
        return Outcome(
            event="shipment.container_archived",
            payload={"container_id": str(row.id), "container_number": row.container_number},
            changes={f"container.{row.id}.archived_at": {"from": None, "to": now.isoformat()}},
            subject_id=row.id,
        )

    async def _update_content(self, s: Shipment, p: ContainerContentUpdated) -> Outcome:
        row = await self._r.contents.get_for_shipment(s.id, p.content_id)
        if row is None:
            raise NotFoundError(E["content_not_found"])
        await self._live_container(s, row.container_id)
        values = p.changes.model_dump(exclude_unset=True)
        if values.get("container_id") is not None:
            await self._live_container(s, values["container_id"])
        before = {k: jsonable(getattr(row, k)) for k in values}
        for key, value in values.items():
            setattr(row, key, value)
        if (row.net_weight is not None or row.gross_weight is not None) and row.weight_unit is None:
            raise BadRequestError("Give the weight unit (for example KGM) with the weights.")
        net, gross = row.net_weight, row.gross_weight
        if net is not None and gross is not None and gross < net:
            raise BadRequestError("Gross weight can't be less than net weight.")
        if row.volume is not None and row.volume_unit is None:
            raise BadRequestError("Give the volume unit (for example MTQ) with the volume.")
        diff = {
            k: {"from": before[k], "to": jsonable(getattr(row, k))}
            for k in values
            if before[k] != jsonable(getattr(row, k))
        }
        if not diff:
            return unchanged(row.container_id)
        await self._r.contents.flush()
        await self.check_allocation(s, row.shipment_line_id)
        return Outcome(
            event="shipment.container_content_updated",
            payload={
                "content_id": str(row.id),
                "container_id": str(row.container_id),
                "line_id": str(row.shipment_line_id),
                "fields": sorted(diff),
            },
            changes={f"content.{row.id}.{k}": v for k, v in diff.items()},
            subject_id=row.container_id,
        )

    async def _remove_content(self, s: Shipment, p: ContainerContentRemoved) -> Outcome:
        row = await self._r.contents.get_for_shipment(s.id, p.content_id)
        if row is None:
            raise NotFoundError(E["content_not_found"])
        await self._live_container(s, row.container_id)
        container_id, line_id, count = row.container_id, row.shipment_line_id, row.packages_count
        await self._r.contents.delete(row)
        return Outcome(
            event="shipment.container_content_removed",
            payload={
                "content_id": str(p.content_id),
                "container_id": str(container_id),
                "line_id": str(line_id),
                "packages_count": count,
            },
            subject_id=container_id,
        )

    async def check_allocation(self, s: Shipment, line_id: uuid.UUID) -> None:
        """What a cargo line put into containers can't exceed the line (packages, weights)."""
        line = await self._r.lines.get_for_shipment(s.id, line_id)
        if line is None:  # pragma: no cover - contents reference the shipment's lines
            return
        contents = await self._r.contents.for_line(line.id)
        packed = sum(c.packages_count for c in contents)
        if line.packages_count is not None and packed > line.packages_count:
            raise _over(line.line_no, "packages", line.packages_count, packed)
        if line.weight_unit is None:
            return
        for attr in ("gross_weight", "net_weight"):
            limit: Decimal | None = getattr(line, attr)
            if limit is None:
                continue
            total = Decimal(0)
            for c in contents:
                value: Decimal | None = getattr(c, attr)
                if value is not None and c.weight_unit is not None:
                    total += convert(value, c.weight_unit, line.weight_unit)
            if total > limit + WEIGHT_SLACK:
                what = f"{attr.replace('_', ' ')} ({line.weight_unit})"
                raise _over(line.line_no, what, _plain(limit), _plain(total))

    # ================================================================ milestones

    async def _update_milestone(
        self, s: Shipment, p: MilestoneUpdated, *, now: datetime
    ) -> Outcome:
        row = await self._r.milestones.get_for_shipment(s.id, p.milestone_id)
        if row is None:
            raise NotFoundError(E["milestone_not_found"])
        values = p.changes.model_dump(exclude_unset=True, exclude={"remark", "source"})
        if values.get("actual_at") is not None and values["actual_at"] > now + ACTUAL_TOLERANCE:
            raise BadRequestError(E["milestone_actual_future"], details={"field": "actual_at"})
        times = (row.planned_at, row.actual_at)
        before = {k: jsonable(getattr(row, k)) for k in values}
        for key, value in values.items():
            setattr(row, key, value)
        if row.planned_at is None and row.actual_at is None:
            raise BadRequestError(E["milestone_needs_time"])
        diff = {
            k: {"from": before[k], "to": jsonable(getattr(row, k))}
            for k in values
            if before[k] != jsonable(getattr(row, k))
        }
        if not diff:
            return unchanged(row.id)
        # Whoever changed it last reported it (a person, unless the update says otherwise).
        row.source = p.changes.source.value
        await self._r.milestones.flush()
        await self._revise(s, row, times, remark=p.changes.remark, source=p.changes.source, now=now)
        self.eta_follows(s, row, p.changes.source)
        return Outcome(
            event="shipment.milestone_updated",
            payload={
                "milestone_id": str(row.id),
                "code": row.code,
                "planned_at": iso(row.planned_at),
                "actual_at": iso(row.actual_at),
                "fields": sorted(diff),
            },
            changes={f"milestone.{row.code}.{k}": v for k, v in diff.items()},
            subject_id=row.id,
        )

    async def _remove_milestone(self, s: Shipment, p: MilestoneRemoved) -> Outcome:
        row = await self._r.milestones.get_for_shipment(s.id, p.milestone_id)
        if row is None:
            raise NotFoundError(E["milestone_not_found"])
        payload = {
            "milestone_id": str(row.id),
            "code": row.code,
            "planned_at": iso(row.planned_at),
            "actual_at": iso(row.actual_at),
        }
        await self._r.milestones.delete(row)
        return Outcome(
            event="shipment.milestone_removed",
            payload=payload,
            changes={
                f"milestone.{row.code}": {
                    "from": payload["actual_at"] or payload["planned_at"],
                    "to": None,
                }
            },
            subject_id=p.milestone_id,
        )

    async def _revise(
        self,
        s: Shipment,
        row: Milestone,
        before: tuple[datetime | None, datetime | None],
        *,
        remark: str | None,
        source: MilestoneSource,
        now: datetime,
    ) -> None:
        """Keep the milestone's earlier times when its planned or actual time changed."""
        planned, actual = before
        if planned == row.planned_at and actual == row.actual_at:
            return
        await self._r.milestone_revisions.add(
            MilestoneRevision(
                tenant_id=self._ctx.tenant_id,
                shipment_id=s.id,
                milestone_id=row.id,
                code=row.code,
                planned_before=planned,
                planned_after=row.planned_at,
                actual_before=actual,
                actual_after=row.actual_at,
                remark=remark,
                source=source.value,
                actor_type=self._ctx.actor_type.value,
                actor_id=self._ctx.actor_id,
                revised_at=now,
            )
        )

    @staticmethod
    def eta_follows(s: Shipment, row: Milestone, source: MilestoneSource) -> None:
        """A person's revised planned arrival is the shipment's ETA (SHP-15), until it has
        arrived. Live tracking moves the ETA itself (`ScheduleUpdated`, which measures the delay
        against the first ETA it saw, ADR 0056), so its milestones don't."""
        if source is not MilestoneSource.MANUAL or row.code != M.ARRIVED.value:
            return
        if row.actual_at is not None or row.planned_at is None:
            return
        if s.etd is not None and row.planned_at < s.etd:
            raise BadRequestError("ETA can't be before ETD.", details={"field": "planned_at"})
        s.eta = row.planned_at

    # ================================================================ required documents

    async def _add_requirement(self, s: Shipment, p: RequirementAdded, *, now: datetime) -> Outcome:
        await self.requirements.ensure(s, now=now)
        data = p.requirement
        if data.owner_user_id is not None:
            await self._require_member(data.owner_user_id)
        code = data.document_type_code
        rows = {r.document_type_code: r for r in await self._r.requirements.for_shipment(s.id)}
        row = rows.get(code)
        if row is not None and row.is_required:
            raise _conflict("requirement_exists", "requirement_exists", document_type_code=code)
        values: dict[str, Any] = {
            "name": data.name or copy.DOCUMENT_TYPES.get(code, code),
            "provider": data.provider.value,
            "needed_by_stage": data.needed_by_stage.value,
            "level": data.level.value,
            "rules_source": MANUAL_SOURCE,
            "is_required": True,
            "added_manually": True,
            "owner_user_id": data.owner_user_id,
            "due_at": data.due_at,
            "note": data.note,
            "computed_at": now,
        }
        if row is None:
            row = await self._r.requirements.add(
                ShipmentDocRequirement(
                    tenant_id=self._ctx.tenant_id,
                    shipment_id=s.id,
                    document_type_code=code,
                    reasons=[],
                    notes=[],
                    sources=[],
                    depends_on=[],
                    status=RequiredDocStatus.MISSING.value,
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(row, key, value)
        RequirementSync._apply_status(row, await self.requirements.documents(s.id))
        await self._r.requirements.flush()
        return Outcome(
            event="shipment.requirement_added",
            payload={"document_type_code": code, "name": row.name},
            changes={
                "required_documents": {"added": [code], "removed": []},
                f"required_documents.{code}.added_manually": {"from": False, "to": True},
            },
            subject_id=row.id,
        )

    async def _update_requirement(
        self, s: Shipment, p: RequirementUpdated, *, now: datetime
    ) -> Outcome:
        await self.requirements.ensure(s, now=now)
        row = next(
            (
                r
                for r in await self._r.requirements.for_shipment(s.id, only_required=True)
                if r.document_type_code == p.document_type_code
            ),
            None,
        )
        if row is None:
            raise NotFoundError(
                copy.SHIPMENT["requirement_not_found"],
                details={"document_type_code": p.document_type_code},
            )
        if p.changes.rule_fields() and row.rules_source != MANUAL_SOURCE:
            raise UnprocessableError(
                E["requirement_rule_fields"], details={"code": "requirement_rule_fields"}
            )
        values = p.changes.model_dump(exclude_unset=True)
        if values.get("owner_user_id") is not None:
            await self._require_member(values["owner_user_id"])
        for key in ("level", "needed_by_stage", "provider"):
            if values.get(key) is not None:
                values[key] = values[key].value
        before = {k: jsonable(getattr(row, k)) for k in values}
        for key, value in values.items():
            setattr(row, key, value)
        code = row.document_type_code
        diff = {
            f"required_documents.{code}.{k}": {"from": before[k], "to": jsonable(getattr(row, k))}
            for k in values
            if before[k] != jsonable(getattr(row, k))
        }
        if not diff:
            return unchanged(row.id)
        await self._r.requirements.flush()
        return Outcome(
            event="shipment.requirement_updated",
            payload={
                "document_type_code": code,
                "fields": sorted(k.rsplit(".", 1)[1] for k in diff),
                "owner_user_id": str(row.owner_user_id) if row.owner_user_id else None,
                "due_at": iso(row.due_at),
            },
            changes=diff,
            subject_id=row.id,
        )

    # ================================================================ VGM (ADR 0091)

    async def _declare_vgm(self, s: Shipment, p: VgmDeclared, *, now: datetime) -> Outcome:
        container = await self._live_container(s, p.container_id)
        if container.container_number is None:
            raise _conflict("vgm_no_number", "container_number_required")
        d = p.declaration
        current = await self._r.vgm.current_for(container.id)
        if current is not None:
            current.is_current = False
            current.superseded_at = now
            await self._r.vgm.flush()
        row = await self._r.vgm.add(
            VgmDeclaration(
                tenant_id=self._ctx.tenant_id,
                shipment_id=s.id,
                container_id=container.id,
                container_number=container.container_number,
                is_current=True,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{
                    **d.model_dump(),
                    "method": d.method.value,
                    "mass_unit": d.mass_unit.value,
                },
            )
        )
        unit = container.weight_unit or d.mass_unit.value
        before = {
            "vgm_weight": jsonable(container.vgm_weight),
            "vgm_method": container.vgm_method,
        }
        if container.weight_unit is None:
            container.weight_unit = unit
        container.vgm_weight = in_unit(d.verified_gross_mass, d.mass_unit.value, unit)
        container.vgm_method = d.method.value
        if container.tare_weight is None and d.tare_mass is not None:
            container.tare_weight = in_unit(d.tare_mass, d.mass_unit.value, unit)
        if d.method is VgmMethod.METHOD_2 and d.cargo_mass is not None:
            cargo = d.cargo_mass + (d.packing_mass or Decimal(0))
            container.cargo_weight = in_unit(cargo, d.mass_unit.value, unit)
        container.vgm_submitted_at = d.submitted_at
        await self._r.containers.flush()
        submitted = await self._vgm_submitted(s, now=now)
        return Outcome(
            event="shipment.vgm_declared",
            payload={
                "container_id": str(container.id),
                "container_number": container.container_number,
                "method": d.method.value,
                "verified_gross_mass": jsonable(d.verified_gross_mass),
                "mass_unit": d.mass_unit.value,
                "document_id": str(d.document_id) if d.document_id else None,
                "doc_number": d.doc_number,
                **({"vgm_submitted": True} if submitted else {}),
            },
            changes={
                f"container.{container.id}.vgm_weight": {
                    "from": before["vgm_weight"],
                    "to": jsonable(container.vgm_weight),
                },
                f"container.{container.id}.vgm_method": {
                    "from": before["vgm_method"],
                    "to": container.vgm_method,
                },
            },
            subject_id=row.id,
        )

    async def _vgm_submitted(self, s: Shipment, *, now: datetime) -> bool:
        """Every live container's VGM sent to the carrier: the VGM cut-off is done
        (`VGM_SUBMITTED`, its reminders stop). True when this recorded it."""
        containers = await self._r.containers.for_shipment(s.id)
        if not containers:
            return False
        declared = await self._r.vgm.current_for_containers([c.id for c in containers])
        times = [declared[c.id].submitted_at if c.id in declared else None for c in containers]
        if any(t is None for t in times):
            return False
        at = max(t for t in times if t is not None)
        row = await self._r.milestones.get_by_code(s.id, M.VGM_SUBMITTED.value)
        if row is not None and row.actual_at is not None:
            return False
        if row is None:
            await self._r.milestones.add(
                Milestone(
                    tenant_id=self._ctx.tenant_id,
                    shipment_id=s.id,
                    code=M.VGM_SUBMITTED.value,
                    actual_at=at,
                    source=MilestoneSource.SYSTEM.value,
                )
            )
        else:
            planned = row.planned_at
            row.actual_at = at
            await self._r.milestones.flush()
            await self._revise(
                s, row, (planned, None), remark=None, source=MilestoneSource.SYSTEM, now=now
            )
        return True

    # ================================================================ packing list (ADR 0092)

    async def packing_assessment(self, s: Shipment, pl: PackingList | None) -> packing.Assessment:
        """Totals and consistency checks of the shipment's packing list (read-only)."""
        rows = await self._r.packages.for_list(pl.id) if pl is not None else []
        lines = await self._r.lines.for_shipment(s.id)
        containers = await self._r.containers.for_shipment(s.id)
        contents = await self._r.contents.for_shipment(s.id)
        return packing.assess(
            [row_facts(r) for r in rows],
            [
                packing.LineFacts(
                    id=line.id,
                    line_no=line.line_no,
                    quantity=line.quantity,
                    quantity_unit=line.quantity_unit,
                    packages_count=line.packages_count,
                    net_weight=line.net_weight,
                    gross_weight=line.gross_weight,
                    weight_unit=line.weight_unit,
                )
                for line in lines
            ],
            [
                packing.ContentFacts(c.container_id, c.shipment_line_id, c.packages_count)
                for c in contents
            ],
            overrides=packing.Overrides(
                pl.total_net_weight_kg if pl else None,
                pl.total_gross_weight_kg if pl else None,
                pl.total_volume_m3 if pl else None,
            ),
            container_numbers={c.id: c.container_number for c in containers},
        )

    async def _save_packing_list(self, s: Shipment, p: PackingListSaved) -> Outcome:
        write = p.packing_list
        pl = await self._r.packing_lists.for_shipment(s.id)
        final = pl is not None and pl.status == PackingListStatus.FINAL.value
        if final and write.revision_reason is None:
            raise _conflict("packing_list_final", "packing_list_final")
        lines = {line.id for line in await self._r.lines.for_shipment(s.id)}
        containers = {c.id for c in await self._r.containers.for_shipment(s.id)}
        for i, row in enumerate(write.packages):
            if row.shipment_line_id not in lines:
                raise UnprocessableError(
                    E["package_line_not_found"], details={"code": "line_not_found", "row": i}
                )
            if row.container_id is not None and row.container_id not in containers:
                raise UnprocessableError(
                    E["package_container_not_found"],
                    details={"code": "container_not_found", "row": i},
                )
        before_rows = 0
        before_status: str | None = None
        if pl is None:
            pl = await self._r.packing_lists.add(
                PackingList(
                    tenant_id=self._ctx.tenant_id,
                    shipment_id=s.id,
                    status=PackingListStatus.DRAFT.value,
                    created_by=self._ctx.actor_id,
                )
            )
        else:
            before_rows = len(await self._r.packages.for_list(pl.id))
            before_status = pl.status
        if before_status == PackingListStatus.FINAL.value:
            pl.revision_reason = write.revision_reason
        pl.status = PackingListStatus.DRAFT.value
        pl.shipping_marks = write.shipping_marks
        pl.notes = write.notes
        pl.total_net_weight_kg = write.total_net_weight_kg
        pl.total_gross_weight_kg = write.total_gross_weight_kg
        pl.total_volume_m3 = write.total_volume_m3
        pl.override_reason = write.override_reason
        pl.updated_by = self._ctx.actor_id
        await self._r.packing_lists.flush()
        await self._r.packages.replace(
            pl.id,
            [
                PackingListPackage(
                    tenant_id=self._ctx.tenant_id,
                    packing_list_id=pl.id,
                    seq=i + 1,
                    **row.model_dump(),
                )
                for i, row in enumerate(write.packages)
            ],
        )
        changes: dict[str, Any] = {
            "packing_list.packages": {"from": before_rows, "to": len(write.packages)}
        }
        if before_status != pl.status:
            changes["packing_list.status"] = {"from": before_status, "to": pl.status}
        return Outcome(
            event="shipment.packing_list_saved",
            payload={
                "rows": len(write.packages),
                "packages": sum(r.count for r in write.packages),
                "status": pl.status,
                **({"revision_reason": write.revision_reason} if before_status == "final" else {}),
            },
            changes=changes,
            subject_id=pl.id,
        )

    async def _finalize_packing_list(
        self, s: Shipment, p: PackingListFinalized, *, now: datetime
    ) -> Outcome:
        pl = await self._r.packing_lists.for_shipment(s.id)
        if pl is None:
            raise NotFoundError(E["packing_list_not_found"])
        if pl.status == PackingListStatus.FINAL.value:
            raise _conflict("packing_list_final", "packing_list_final")
        ensure_finalizable(await self.packing_assessment(s, pl))
        pl.status = PackingListStatus.FINAL.value
        pl.finalized_at = now
        pl.finalized_by = self._ctx.actor_id
        pl.revision += 1
        pl.document_id = p.document_id
        pl.generated_document_id = p.generated_document_id
        pl.updated_by = self._ctx.actor_id
        await self._r.packing_lists.flush()
        return Outcome(
            event="shipment.packing_list_finalized",
            payload={
                "revision": pl.revision,
                "document_id": str(p.document_id) if p.document_id else None,
            },
            changes={"packing_list.status": {"from": "draft", "to": "final"}},
            subject_id=pl.id,
        )

    # ================================================================ transport documents

    async def _transport(self, s: Shipment, transport_document_id: uuid.UUID) -> TransportDocument:
        row = await self._r.transport_documents.get_for_shipment(s.id, transport_document_id)
        if row is None:
            raise NotFoundError(E["transport_document_not_found"])
        return row

    async def _check_document(self, s: Shipment, document_id: uuid.UUID | None) -> None:
        if document_id is not None and not await self._r.transport_documents.document_on_shipment(
            s.id, document_id
        ):
            raise UnprocessableError(
                E["document_not_on_shipment"], details={"code": "document_not_on_shipment"}
            )

    async def _check_number(
        self, s: Shipment, code: str, number: str | None, *, except_id: uuid.UUID | None
    ) -> None:
        if number is not None and await self._r.transport_documents.number_taken(
            s.id, code, number, except_id=except_id
        ):
            raise ConflictError(
                E["transport_document_number_taken"].format(
                    type=copy.DOCUMENT_TYPES.get(code, code), number=number
                ),
                details={"code": "transport_document_number_taken"},
            )

    async def _record_transport(
        self, s: Shipment, p: TransportDocumentRecorded, *, now: datetime
    ) -> Outcome:
        d = p.document
        await self._check_parties(d.issuer_id)
        booking_id = d.booking_id
        if booking_id is not None:
            await self._booking(s, booking_id)
        else:
            current = await self._r.bookings.current_for(s.id)
            booking_id = current.id if current is not None else None
        await self._check_document(s, d.draft_document_id)
        await self._check_number(s, d.document_type_code.value, d.number, except_id=None)
        values = d.model_dump(exclude={"document_type_code", "draft_received_at", "level"})
        for key in ("bl_form", "freight_terms"):
            if values.get(key) is not None:
                values[key] = values[key].value
        values["booking_id"] = booking_id
        if values.get("freight_terms") is None:
            values["freight_terms"] = s.freight_terms
        row = await self._r.transport_documents.add(
            TransportDocument(
                tenant_id=self._ctx.tenant_id,
                shipment_id=s.id,
                document_type_code=d.document_type_code.value,
                level=(d.level or TransportDocumentLevel.MASTER).value,
                status=TransportDocumentStatus.DRAFT.value,
                draft_received_at=d.draft_received_at or now,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        return Outcome(
            event="shipment.transport_document_recorded",
            payload={
                "transport_document_id": str(row.id),
                "document_type_code": row.document_type_code,
                "number": row.number,
            },
            changes={f"transport_document.{row.id}.status": {"from": None, "to": row.status}},
            subject_id=row.id,
        )

    async def _update_transport(self, s: Shipment, p: TransportDocumentUpdated) -> Outcome:
        row = await self._transport(s, p.transport_document_id)
        values = p.changes.model_dump(exclude_unset=True)
        if row.status in ISSUED and set(values) - AFTER_ISSUE_FIELDS:
            raise _conflict("transport_document_issued", "transport_document_issued")
        if values.get("bl_form") is not None and row.document_type_code != TransportDocumentType.BL:
            raise BadRequestError("bl_form applies to bills of lading only.")
        await self._check_parties(values.get("issuer_id"))
        if values.get("booking_id") is not None:
            await self._booking(s, values["booking_id"])
        await self._check_document(s, values.get("draft_document_id"))
        await self._check_document(s, values.get("document_id"))
        if "number" in values:
            await self._check_number(s, row.document_type_code, values["number"], except_id=row.id)
        for key in ("bl_form", "freight_terms", "level"):
            if values.get(key) is not None:
                values[key] = values[key].value
        before = {k: jsonable(getattr(row, k)) for k in values}
        for key, value in values.items():
            setattr(row, key, value)
        diff = {
            k: {"from": before[k], "to": jsonable(getattr(row, k))}
            for k in values
            if before[k] != jsonable(getattr(row, k))
        }
        if not diff:
            return unchanged(row.id)
        reset = row.status == TransportDocumentStatus.DRAFT_APPROVED and bool(
            set(diff) - NON_CONTENT_FIELDS
        )
        if reset:
            # Something the carrier prints changed: the draft needs approving again.
            diff["status"] = {"from": row.status, "to": TransportDocumentStatus.DRAFT.value}
            row.status = TransportDocumentStatus.DRAFT.value
            row.draft_approved_at = None
            row.draft_approved_by = None
        row.updated_by = self._ctx.actor_id
        await self._r.transport_documents.flush()
        return Outcome(
            event="shipment.transport_document_updated",
            payload={
                "transport_document_id": str(row.id),
                "fields": sorted(diff),
                **({"approval_reset": True} if reset else {}),
            },
            changes={f"transport_document.{row.id}.{k}": v for k, v in diff.items()},
            subject_id=row.id,
        )

    def _move(self, row: TransportDocument, to: TransportDocumentStatus) -> None:
        order = list(TransportDocumentStatus)
        current = TransportDocumentStatus(row.status)
        if order.index(to) != order.index(current) + 1:
            raise ConflictError(
                E["transport_document_transition"].format(
                    from_=copy.TRANSPORT_DOCUMENT_STATUS_LABELS[current.value],
                    to=copy.TRANSPORT_DOCUMENT_STATUS_LABELS[to.value],
                ),
                details={"code": "illegal_transition", "from": current.value, "to": to.value},
            )
        row.status = to.value
        row.updated_by = self._ctx.actor_id

    def _transport_outcome(
        self, row: TransportDocument, event: str, before: str, **payload: Any
    ) -> Outcome:
        return Outcome(
            event=f"shipment.{event}",
            payload={
                "transport_document_id": str(row.id),
                "document_type_code": row.document_type_code,
                "number": row.number,
                **payload,
            },
            changes={f"transport_document.{row.id}.status": {"from": before, "to": row.status}},
            subject_id=row.id,
        )

    async def _approve_transport_draft(
        self, s: Shipment, p: TransportDocumentDraftApproved, *, now: datetime
    ) -> Outcome:
        row = await self._transport(s, p.transport_document_id)
        before = row.status
        self._move(row, TransportDocumentStatus.DRAFT_APPROVED)
        row.draft_approved_at = now
        row.draft_approved_by = self._ctx.actor_id
        await self._r.transport_documents.flush()
        return self._transport_outcome(row, "transport_document_draft_approved", before)

    async def _issue_transport(
        self, s: Shipment, p: TransportDocumentIssued, *, now: datetime
    ) -> Outcome:
        row = await self._transport(s, p.transport_document_id)
        before = row.status
        self._move(row, TransportDocumentStatus.ISSUED)
        data = p.issue
        number = data.number or row.number
        if number is None:
            raise UnprocessableError(
                E["transport_document_number"], details={"code": "number_required"}
            )
        await self._check_number(s, row.document_type_code, number, except_id=row.id)
        await self._check_document(s, data.document_id)
        row.number = number
        row.issue_date = data.issue_date
        row.issued_at = now
        for key in ("place_of_issue", "on_board_date", "originals_count", "copies_count"):
            value = getattr(data, key)
            if value is not None:
                setattr(row, key, value)
        if data.document_id is not None:
            row.document_id = data.document_id
        await self._r.transport_documents.flush()
        return self._transport_outcome(
            row,
            "transport_document_issued",
            before,
            issue_date=row.issue_date.isoformat(),
            on_board_date=row.on_board_date.isoformat() if row.on_board_date else None,
        )

    async def _release_transport(
        self, s: Shipment, p: TransportDocumentReleased, *, now: datetime
    ) -> Outcome:
        row = await self._transport(s, p.transport_document_id)
        data = p.release
        at = data.released_at or now
        if at > now + ACTUAL_TOLERANCE:
            raise BadRequestError(E["milestone_actual_future"], details={"field": "released_at"})
        await self._check_parties(data.released_to_id)
        before = row.status
        self._move(row, TransportDocumentStatus.RELEASED)
        row.released_at = at
        row.release_method = data.method.value
        row.release_reference = data.reference
        row.released_to_id = data.released_to_id
        await self._r.transport_documents.flush()
        return self._transport_outcome(
            row, "transport_document_released", before, method=data.method.value
        )


# ---------------------------------------------------------------- helpers


def ensure_finalizable(assessment: packing.Assessment) -> None:
    """409 with every blocking finding while the packing list disagrees with lines or contents."""
    if not assessment.rows:
        raise _conflict("packing_list_empty", "packing_list_empty")
    if assessment.can_finalize:
        return
    raise ConflictError(
        E["packing_list_inconsistent"],
        details={
            "code": "packing_list_inconsistent",
            "checks": [
                {"code": c.code.value, "message": c.message, "data": c.data}
                for c in assessment.checks
                if c.blocking
            ],
        },
    )


def row_facts(r: PackingListPackage) -> packing.RowFacts:
    return packing.RowFacts(
        shipment_line_id=r.shipment_line_id,
        container_id=r.container_id,
        package_from=r.package_from,
        package_to=r.package_to,
        quantity_per_package=r.quantity_per_package,
        quantity_unit=r.quantity_unit,
        net_weight_per_package=r.net_weight_per_package,
        gross_weight_per_package=r.gross_weight_per_package,
        weight_unit=r.weight_unit,
        length=r.length,
        width=r.width,
        height=r.height,
        dimension_unit=r.dimension_unit,
        volume_per_package=r.volume_per_package,
        volume_unit=r.volume_unit,
    )


def _dependent(kind: str, count: int, refs: list[str] | None = None) -> dict[str, Any]:
    return {
        "subject_type": kind,
        "label": copy.SUBJECT_LABELS.get(kind, kind),
        "count": count,
        "refs": [r for r in (refs or []) if r],
    }


def _over(line_no: int, what: str, available: object, allocated: object) -> ConflictError:
    return ConflictError(
        E["over_allocated"].format(
            line=line_no, available=available, what=what, allocated=allocated
        ),
        details={
            "code": "over_allocated",
            "line_no": line_no,
            "what": what,
            "available": str(available),
            "allocated": str(allocated),
        },
    )


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")
