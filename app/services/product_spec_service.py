"""Specifications of a product grade (PRD-03e, PRD-06; ADR 0133).

A specification is versioned per grade: drafts change freely; `PATCH {status: active}` puts one in
force from its `effective_from` date and supersedes the version in force (which then ends the day
before). An active or superseded version is frozen except for its title and notes, because
inspections were judged against it: a new version is created instead (`based_on_spec_id` copies
the parameters). `DELETE` archives, refused while inspections use the version.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Any, NoReturn

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.quality_constants import FROZEN_SPEC_STATUSES, ParameterKind, SpecStatus
from app.models.product import Product
from app.models.quality import ProductSpec, ProductSpecParameter
from app.repositories.quality import QualityRepositories
from app.schemas.quality import (
    SpecCreate,
    SpecPage,
    SpecParameterIn,
    SpecParameterRead,
    SpecRead,
    SpecUpdate,
)
from app.services.product_records import ProductRecords
from app.services.quality.evaluation import ParameterRule
from app.services.quality.formatting import specification_text
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import ensure_not_archived

DEFAULT_GRADE = "Standard"
_HEADER_FIELDS = ("title", "effective_from", "effective_to", "notes")
_PARAMETER_FIELDS = (
    "name",
    "method",
    "kind",
    "unit",
    "min_value",
    "max_value",
    "min_inclusive",
    "max_inclusive",
    "target_value",
    "typical_value",
    "round_to",
    "accepted_values",
    "required",
    "notes",
)


def rule_of(p: ProductSpecParameter) -> ParameterRule:
    return ParameterRule(
        kind=ParameterKind(p.kind),
        unit=p.unit,
        min_value=p.min_value,
        max_value=p.max_value,
        min_inclusive=p.min_inclusive,
        max_inclusive=p.max_inclusive,
        round_to=p.round_to,
        accepted_values=tuple(p.accepted_values),
    )


def parameter_read(p: ProductSpecParameter) -> SpecParameterRead:
    return SpecParameterRead(
        id=p.id,
        position=p.position,
        name=p.name,
        method=p.method,
        kind=ParameterKind(p.kind),
        unit=p.unit,
        min_value=p.min_value,
        max_value=p.max_value,
        min_inclusive=p.min_inclusive,
        max_inclusive=p.max_inclusive,
        target_value=p.target_value,
        typical_value=p.typical_value,
        round_to=p.round_to,
        accepted_values=list(p.accepted_values),
        required=p.required,
        notes=p.notes,
        specification=specification_text(rule_of(p)),
    )


def spec_read(spec: ProductSpec, parameters: Sequence[ProductSpecParameter]) -> SpecRead:
    return SpecRead(
        id=spec.id,
        product_id=spec.product_id,
        grade=spec.grade,
        revision=spec.revision,
        title=spec.title,
        status=SpecStatus(spec.status),
        status_label=copy.SPEC_STATUS_LABELS[spec.status],
        effective_from=spec.effective_from,
        effective_to=spec.effective_to,
        based_on_id=spec.based_on_id,
        notes=spec.notes,
        parameters=[parameter_read(p) for p in parameters],
        activated_at=spec.activated_at,
        activated_by=spec.activated_by,
        version=spec.version,
        archived_at=spec.archived_at,
        created_at=spec.created_at,
        updated_at=spec.updated_at,
    )


def _refuse(key: str, code: str, **params: str) -> NoReturn:
    raise ConflictError(copy.QUALITY[key].format(**params), details={"code": code})


def _parameter_rows(
    tenant_id: uuid.UUID, spec_id: uuid.UUID, rows: Sequence[SpecParameterIn]
) -> builtins.list[ProductSpecParameter]:
    seen: set[str] = set()
    out: builtins.list[ProductSpecParameter] = []
    for position, row in enumerate(rows):
        key = " ".join(row.name.casefold().split())
        if key in seen:
            raise UnprocessableError(
                copy.QUALITY["parameter_duplicate"].format(name=row.name),
                details={"code": "parameter_duplicate", "name": row.name},
            )
        seen.add(key)
        out.append(
            ProductSpecParameter(
                tenant_id=tenant_id,
                spec_id=spec_id,
                position=position,
                name=row.name,
                method=row.method,
                kind=row.kind.value,
                unit=row.unit,
                min_value=row.min_value,
                max_value=row.max_value,
                min_inclusive=row.min_inclusive,
                max_inclusive=row.max_inclusive,
                target_value=row.target_value,
                typical_value=row.typical_value,
                round_to=row.round_to,
                accepted_values=list(row.accepted_values),
                required=row.required,
                notes=row.notes,
            )
        )
    return out


def _copy_parameters(
    tenant_id: uuid.UUID, spec_id: uuid.UUID, rows: Sequence[ProductSpecParameter]
) -> builtins.list[ProductSpecParameter]:
    return [
        ProductSpecParameter(
            tenant_id=tenant_id,
            spec_id=spec_id,
            position=r.position,
            **{f: getattr(r, f) for f in _PARAMETER_FIELDS},
        )
        for r in rows
    ]


def _parameters_audit(rows: Sequence[ProductSpecParameter]) -> builtins.list[str]:
    return [specification_line(r) for r in rows]


def specification_line(p: ProductSpecParameter) -> str:
    method = f" [{p.method}]" if p.method else ""
    return f"{p.name}{method}: {specification_text(rule_of(p))}"


class ProductSpecService:
    def __init__(
        self,
        records: ProductRecords,
        repos: QualityRepositories,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._p = records
        self._r = repos
        self._ctx = records.ctx
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        product_id: uuid.UUID,
        *,
        grade: str | None = None,
        status: SpecStatus | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> SpecPage:
        ensure_can_see_archived(self._permissions, include_archived)
        await self._p.product(product_id)
        rows, next_cursor = await self._r.specs.search(
            product_id,
            grade=grade,
            status=status.value if status else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        params = await self._r.parameters.for_specs([s.id for s in rows])
        return SpecPage(
            items=[spec_read(s, params.get(s.id, [])) for s in rows], next_cursor=next_cursor
        )

    async def get(self, product_id: uuid.UUID, spec_id: uuid.UUID) -> SpecRead:
        await self._p.product(product_id)
        spec = await self._spec(product_id, spec_id)
        return spec_read(spec, await self._r.parameters.for_spec(spec.id))

    # ---------------------------------------------------------------- writes

    async def create(self, product_id: uuid.UUID, data: SpecCreate) -> SpecRead:
        product = await self._p.product(product_id, lock=True, write=True)
        grade = data.grade or product.grade or DEFAULT_GRADE
        based_on: ProductSpec | None = None
        if data.based_on_spec_id is not None:
            based_on = await self._r.specs.get(data.based_on_spec_id)
            if based_on is None or based_on.product_id != product.id:
                raise UnprocessableError(
                    copy.QUALITY["spec_based_on_other_product"],
                    details={"code": "spec_based_on_other_product"},
                )
        spec = await self._r.specs.add(
            ProductSpec(
                tenant_id=self._ctx.tenant_id,
                product_id=product.id,
                grade=grade,
                revision=await self._r.specs.next_revision(product.id, grade),
                title=data.title,
                status=SpecStatus.DRAFT.value,
                effective_from=data.effective_from,
                effective_to=data.effective_to,
                based_on_id=based_on.id if based_on else None,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if data.parameters:
            rows = _parameter_rows(self._ctx.tenant_id, spec.id, data.parameters)
        elif based_on is not None:
            rows = _copy_parameters(
                self._ctx.tenant_id, spec.id, await self._r.parameters.for_spec(based_on.id)
            )
        else:
            rows = []
        await self._r.parameters.replace(spec.id, rows)
        await self._r.specs.refresh(spec)
        parameters = await self._r.parameters.for_spec(spec.id)
        after = self._audit_view(spec, parameters)
        await self._p.record(
            product,
            action=AuditAction.CREATE,
            summary=copy.QUALITY["spec_added"].format(
                grade=spec.grade, revision=spec.revision, sku=product.sku
            ),
            changes={f"spec.{spec.id}.{k}": v for k, v in changes_between({}, after).items()},
            event="product.spec_added",
            payload={"spec_id": str(spec.id), "grade": spec.grade, "revision": spec.revision},
        )
        return spec_read(spec, parameters)

    async def update(
        self,
        product_id: uuid.UUID,
        spec_id: uuid.UUID,
        data: SpecUpdate,
        *,
        expected_version: int,
    ) -> SpecRead:
        product = await self._p.product(product_id, lock=True, write=True)
        spec = await self._spec(product_id, spec_id, lock=True)
        ensure_not_archived(spec.archived_at)
        ensure_version(expected_version, spec.version)
        sent = data.model_dump(exclude_unset=True)
        frozen = SpecStatus(spec.status) in FROZEN_SPEC_STATUSES
        if frozen and set(sent) - {"title", "notes"}:
            _refuse("spec_frozen", "spec_frozen")
        before_params = await self._r.parameters.for_spec(spec.id)
        before = self._audit_view(spec, before_params)
        for field in _HEADER_FIELDS:
            if field in sent:
                setattr(spec, field, sent[field])
        if spec.effective_from and spec.effective_to and spec.effective_from > spec.effective_to:
            raise UnprocessableError(
                copy.QUALITY["spec_effective_order"], details={"code": "effective_order"}
            )
        if data.parameters is not None:
            await self._r.parameters.replace(
                spec.id, _parameter_rows(self._ctx.tenant_id, spec.id, data.parameters)
            )
        event = "product.spec_updated"
        summary = copy.QUALITY["spec_updated"]
        if data.status is SpecStatus.ACTIVE:
            await self._activate(spec)
            event, summary = "product.spec_activated", copy.QUALITY["spec_activated"]
        spec.version += 1
        spec.updated_by = self._ctx.actor_id
        await self._r.specs.flush()
        await self._r.specs.refresh(spec)
        parameters = await self._r.parameters.for_spec(spec.id)
        diff = changes_between(before, self._audit_view(spec, parameters))
        if diff:
            await self._p.record(
                product,
                summary=summary.format(
                    grade=spec.grade,
                    revision=spec.revision,
                    sku=product.sku,
                    date=spec.effective_from.isoformat() if spec.effective_from else "",
                ),
                changes={f"spec.{spec.id}.{k}": v for k, v in diff.items()},
                event=event,
                payload={"spec_id": str(spec.id), "fields": sorted(diff)},
            )
        return spec_read(spec, parameters)

    async def _activate(self, spec: ProductSpec) -> None:
        if spec.status != SpecStatus.DRAFT.value:  # pragma: no cover - frozen refused earlier
            _refuse("spec_draft_only", "spec_not_draft")
        if spec.effective_from is None:
            raise UnprocessableError(
                copy.QUALITY["spec_effective_from_required"],
                details={"code": "effective_from_required"},
            )
        if not await self._r.parameters.for_spec(spec.id):
            _refuse("spec_no_parameters", "spec_no_parameters")
        current = await self._r.specs.active_for(spec.product_id, spec.grade, lock=True)
        if current is not None and current.id != spec.id:
            assert current.effective_from is not None
            if current.effective_from >= spec.effective_from:
                _refuse(
                    "spec_effective_before_current",
                    "effective_before_current",
                    date=current.effective_from.isoformat(),
                )
            ends = spec.effective_from - timedelta(days=1)
            current.status = SpecStatus.SUPERSEDED.value
            if current.effective_to is None or current.effective_to > ends:
                current.effective_to = ends
            current.version += 1
            current.updated_by = self._ctx.actor_id
            # The superseded version leaves the "one in force" index before this one enters it.
            await self._r.specs.flush()
        spec.status = SpecStatus.ACTIVE.value
        spec.activated_at = clock.now()
        spec.activated_by = self._ctx.actor_id

    async def archive(
        self, product_id: uuid.UUID, spec_id: uuid.UUID, *, expected_version: int
    ) -> None:
        """Archive (ADR 0074): 409 `has_dependents` while inspections were judged against it."""
        product = await self._p.product(product_id, lock=True, write=True)
        spec = await self._spec(product_id, spec_id, lock=True)
        ensure_not_archived(spec.archived_at)
        ensure_version(expected_version, spec.version)
        blocker = await self._r.inspections.using_spec(spec.id)
        ensure_no_dependents([blocker] if blocker else [], message=copy.QUALITY["spec_in_use"])
        at = clock.now()
        spec.archived_at = at
        spec.version += 1
        spec.updated_by = self._ctx.actor_id
        await self._r.specs.flush()
        await self._p.record(
            product,
            action=AuditAction.ARCHIVE,
            summary=copy.QUALITY["spec_archived"].format(
                grade=spec.grade, revision=spec.revision, sku=product.sku
            ),
            changes={f"spec.{spec.id}.archived_at": {"from": None, "to": jsonable(at)}},
            event="product.spec_archived",
            payload={"spec_id": str(spec.id), "grade": spec.grade, "revision": spec.revision},
        )

    # ---------------------------------------------------------------- helpers

    async def _spec(
        self, product_id: uuid.UUID, spec_id: uuid.UUID, *, lock: bool = False
    ) -> ProductSpec:
        spec = await self._r.specs.get_for_product(product_id, spec_id, lock=lock)
        if spec is None:
            raise NotFoundError(copy.QUALITY["spec_not_found"], context={"spec_id": str(spec_id)})
        return spec

    @staticmethod
    def _audit_view(
        spec: ProductSpec, parameters: Sequence[ProductSpecParameter]
    ) -> dict[str, Any]:
        return {
            "grade": spec.grade,
            "revision": spec.revision,
            "title": spec.title,
            "status": spec.status,
            "effective_from": jsonable(spec.effective_from),
            "effective_to": jsonable(spec.effective_to),
            "notes": spec.notes,
            "parameters": _parameters_audit(parameters),
        }


def product_grade(product: Product) -> str:
    return product.grade or DEFAULT_GRADE
