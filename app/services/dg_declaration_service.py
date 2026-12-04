"""The dangerous goods declaration of a shipment (SHP-20, ADR 0352).

A carrier needs a Dangerous Goods Declaration (IMDG Code 5.4.1) and a container packing
certificate (5.4.2) for every DG consignment. The DG data per product (UN number, proper shipping
name, class, packing group...) lives on the product and is **never copied** here: every read takes
it fresh from the product, so a correction there shows up at once. The declaration stores only
what a person adds: the 24-hour emergency contact, who signs and where, who packed the container,
additional information, and per line the technical name, limited quantity and net quantity.

One declaration per shipment, created on the first read. Generating the DGD through the document
engine needs a complete declaration (`missing` is empty) and makes it `final`; changing a final
declaration needs a revision reason and returns it to `draft`, and the next DGD is a new version
of the same document (ADR 0095).

Order of answers on a write: the shipment (404), DG lines (409 `no_dg_lines`), a final declaration
without a reason (422 `revision_reason_required`), the version (412), unknown lines
(422 `dg_line_unknown`), line values (422 `dg_line_invalid`).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.dg_declaration import DgDeclaration
from app.models.shipment import ContainerContent, Shipment
from app.repositories.compose import ComposeRepositories
from app.repositories.dg_declaration import DgDeclarationRepository
from app.schemas.dg_declaration import (
    HEADER_FIELDS,
    LINE_FIELDS,
    DgDeclarationLine,
    DgDeclarationRead,
    DgDeclarationStatus,
    DgDeclarationWrite,
    plain_decimal,
)
from app.services.compose.context import DgDeclarationLineSnap, DgDeclarationSnap, kg
from app.validators.units import UNITS, Dimension, normalize_unit

SUBJECT = "shipment"
EVENT = "shipment.dg_declaration_updated"
T = copy.DG_DECLARATION
LABELS = copy.DG_DECLARATION_FIELD_LABELS

# The header fields a DGD can't be generated without (ADR 0352).
REQUIRED_HEADER: Final = (
    "emergency_contact_name",
    "emergency_contact_phone",
    "signatory_name",
    "place_of_signing",
)
# A proper shipping name ending in "N.O.S." (not otherwise specified) needs the technical name of
# the goods next to it on the declaration. TODO(verify): IMDG Code 3.1.2.8 (technical names of
# n.o.s. and generic entries), against the current amendment of the IMDG Code.
NOS_MARK: Final = "N.O.S."
# The net quantity of dangerous goods is a mass or a volume.
QUANTITY_DIMENSIONS: Final = frozenset({Dimension.MASS, Dimension.VOLUME})
MIN_REASON: Final = 5


# ---------------------------------------------------------------- pure helpers


def is_nos(proper_shipping_name: str) -> bool:
    return NOS_MARK in proper_shipping_name.upper()


def missing_fields(
    header: Mapping[str, object], nos_lines: Iterable[tuple[int, str | None]]
) -> list[str]:
    """What must still be filled in before a DGD: the empty required header fields, then
    `lines.<line_no>.technical_name` for each n.o.s. line without its technical name."""
    missing = [f for f in REQUIRED_HEADER if not header.get(f)]
    missing += [f"lines.{no}.technical_name" for no, name in nos_lines if not name]
    return missing


def details_of(line_details: Mapping[str, Any], line_id: uuid.UUID) -> dict[str, Any]:
    value = line_details.get(str(line_id))
    return dict(value) if isinstance(value, Mapping) else {}


def header_of(row: DgDeclaration | None) -> dict[str, Any]:
    return {f: getattr(row, f) if row is not None else None for f in HEADER_FIELDS}


def containers_by_line(contents: Iterable[ContainerContent]) -> dict[uuid.UUID, list[uuid.UUID]]:
    """The containers holding each shipment line, in the order the contents were given."""
    out: dict[uuid.UUID, list[uuid.UUID]] = {}
    for content in contents:
        ids = out.setdefault(content.shipment_line_id, [])
        if content.container_id not in ids:
            ids.append(content.container_id)
    return out


@dataclass(frozen=True)
class PrintedLine:
    """A DG line as the DGD prints it: its shipment line and its proper shipping name."""

    line_id: uuid.UUID
    line_no: int
    proper_shipping_name: str


def declaration_snapshot(
    row: DgDeclaration | None,
    lines: Sequence[PrintedLine],
    containers: Mapping[uuid.UUID, list[str]],
) -> tuple[DgDeclarationSnap, list[str]]:
    """The declaration as the DGD prints it, and what is still missing (empty: complete).
    `containers` maps a line id to the numbers of the containers holding it."""
    details = dict(row.line_details) if row is not None else {}
    snap_lines = []
    nos: list[tuple[int, str | None]] = []
    for line in lines:
        d = details_of(details, line.line_id)
        quantity = d.get("net_quantity")
        snap_lines.append(
            DgDeclarationLineSnap(
                line_no=line.line_no,
                technical_name=d.get("technical_name"),
                limited_quantity=bool(d.get("limited_quantity")),
                net_quantity=Decimal(str(quantity)) if quantity is not None else None,
                net_quantity_unit=d.get("net_quantity_unit"),
                containers=list(containers.get(line.line_id, [])),
            )
        )
        if is_nos(line.proper_shipping_name):
            nos.append((line.line_no, d.get("technical_name")))
    header = header_of(row)
    snap = DgDeclarationSnap(**header, lines=snap_lines)
    return snap, missing_fields(header, nos)


def incomplete(missing: list[str]) -> ConflictError:
    names = ", ".join(_label(f) for f in missing)
    return ConflictError(
        T["incomplete"].format(fields=names),
        details={"code": "dg_declaration_incomplete", "missing": missing},
    )


def _label(field: str) -> str:
    if field.startswith("lines."):
        _, no, name = field.split(".", 2)
        return f"{LABELS[name].lower()} of line {no}"
    return LABELS[field].lower()


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _line_invalid(line_no: int, line_id: uuid.UUID, field: str, problem: str) -> UnprocessableError:
    return UnprocessableError(
        T["line_invalid"].format(line_no=line_no, problem=T[problem]),
        details={"code": "dg_line_invalid", "line_id": str(line_id), "field": field},
    )


def _unit(raw: str, line_no: int, line_id: uuid.UUID) -> str:
    result = normalize_unit(raw)
    code = result.value
    if not result.ok or code is None or UNITS[code].dimension not in QUANTITY_DIMENSIONS:
        raise _line_invalid(line_no, line_id, "net_quantity_unit", "unit_unknown")
    return code


# ---------------------------------------------------------------- hook (compose)


async def record_generated(
    repos: ComposeRepositories,
    ctx: TenantContext,
    *,
    shipment: Shipment,
    version: int | None,
    document_id: uuid.UUID,
    generated_document_id: uuid.UUID,
    doc_number: str,
) -> None:
    """A DGD was generated from declaration `version`: the declaration becomes `final` and names
    the document. If the declaration changed since it was loaded (another version), it stays as
    it is: the document doesn't print it."""
    declarations = DgDeclarationRepository(repos.templates.db)
    row = await declarations.for_shipment(shipment.id, lock=True)
    if row is None or version is None or row.version != version:
        return
    if (
        row.status == DgDeclarationStatus.FINAL
        and row.document_id == document_id
        and row.generated_document_id == generated_document_id
    ):
        return
    now = clock.now()
    status_before = row.status
    row.status = DgDeclarationStatus.FINAL.value
    row.document_id = document_id
    row.generated_document_id = generated_document_id
    row.doc_number = doc_number
    row.finalized_at = now
    row.signed_at = now
    row.version += 1
    row.updated_by = ctx.actor_id
    await declarations.flush()
    await repos.audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=SUBJECT,
        subject_id=shipment.id,
        summary=T["audit_finalized"].format(name=doc_number)[:500],
        changes={"status": {"from": status_before, "to": row.status}},
    )
    await repos.events.append(
        ctx,
        type=EVENT,
        subject_type=SUBJECT,
        subject_id=shipment.id,
        payload={
            "ref": shipment.ref,
            "fields": ["status"],
            "version": row.version,
            "status": row.status,
            "document_id": str(document_id),
            "doc_number": doc_number,
        },
    )


# ---------------------------------------------------------------- service


@dataclass(frozen=True)
class _DgLine:
    """A shipment line whose product is DG, with the product's current DG data."""

    read: DgDeclarationLine
    printed: PrintedLine


class DgDeclarationService:
    def __init__(
        self, ctx: TenantContext, declarations: DgDeclarationRepository, repos: ComposeRepositories
    ) -> None:
        self._ctx = ctx
        self._declarations = declarations
        self._r = repos

    async def get(self, shipment_id: uuid.UUID) -> DgDeclarationRead:
        shipment = await self._shipment(shipment_id)
        lines = await self._dg_lines(shipment)
        row = await self._ensure(shipment.id)
        return self._read(row, lines)

    async def put(
        self, shipment_id: uuid.UUID, data: DgDeclarationWrite, *, expected_version: int
    ) -> DgDeclarationRead:
        shipment = await self._shipment(shipment_id)
        lines = await self._dg_lines(shipment)
        row = await self._ensure(shipment.id, lock=True)
        reopening = row.status == DgDeclarationStatus.FINAL
        reason = (data.revision_reason or "").strip()
        if reopening and len(reason) < MIN_REASON:
            raise UnprocessableError(
                T["revision_reason_required"], details={"code": "revision_reason_required"}
            )
        ensure_version(expected_version, row.version)

        by_id = {line.printed.line_id: line.printed for line in lines}
        for entry in data.lines or []:
            if entry.line_id not in by_id:
                raise UnprocessableError(
                    T["line_unknown"].format(line_id=entry.line_id),
                    details={"code": "dg_line_unknown", "line_id": str(entry.line_id)},
                )

        before_header = header_of(row)
        after_header = dict(before_header)
        for field in HEADER_FIELDS:
            if field in data.model_fields_set:
                after_header[field] = _text(getattr(data, field))

        before_details = {k: dict(v) for k, v in dict(row.line_details).items()}
        after_details = {k: dict(v) for k, v in before_details.items()}
        before_flat: dict[str, Any] = {}
        after_flat: dict[str, Any] = {}
        for entry in data.lines or []:
            printed = by_id[entry.line_id]
            key = str(entry.line_id)
            current = dict(after_details.get(key, {}))
            for field in LINE_FIELDS:
                if field not in entry.model_fields_set:
                    continue
                value: object = getattr(entry, field)
                if field == "technical_name":
                    value = _text(value)
                elif field == "limited_quantity":
                    value = bool(value)
                elif field == "net_quantity":
                    value = plain_decimal(value) if isinstance(value, Decimal) else None
                elif field == "net_quantity_unit":
                    text = _text(value)
                    value = _unit(text, printed.line_no, printed.line_id) if text else None
                current[field] = value
            if current.get("net_quantity") is not None and not current.get("net_quantity_unit"):
                raise _line_invalid(
                    printed.line_no, printed.line_id, "net_quantity_unit", "quantity_without_unit"
                )
            if current.get("net_quantity_unit") and current.get("net_quantity") is None:
                raise _line_invalid(
                    printed.line_no, printed.line_id, "net_quantity", "unit_without_quantity"
                )
            # Store only what is set: an unset value reads as empty (and LQ as no).
            tidy = {f: v for f, v in current.items() if v is not None and v is not False}
            if tidy:
                after_details[key] = tidy
            else:
                after_details.pop(key, None)
            old = before_details.get(key, {})
            for field in LINE_FIELDS:
                name = f"lines.{printed.line_no}.{field}"
                before_flat[name] = old.get(field)
                after_flat[name] = tidy.get(field)

        changed = [f for f in HEADER_FIELDS if before_header[f] != after_header[f]]
        changed += [f for f in after_flat if before_flat[f] != after_flat[f]]
        if changed or reopening:
            for field in HEADER_FIELDS:
                setattr(row, field, after_header[field])
            row.line_details = after_details
            if reopening:
                row.status = DgDeclarationStatus.DRAFT.value
                row.finalized_at = None
                row.signed_at = None
            row.version += 1
            row.updated_by = self._ctx.actor_id
            await self._declarations.flush()
            await self._declarations.refresh(row)
            await self._audit(
                shipment,
                row.version,
                (before_header | before_flat, after_header | after_flat),
                changed,
                reason if reopening else None,
            )
        return self._read(row, lines)

    # ------------------------------------------------------------ steps

    async def _audit(
        self,
        shipment: Shipment,
        version: int,
        values: tuple[dict[str, Any], dict[str, Any]],
        changed: list[str],
        reason: str | None,
    ) -> None:
        changes = changes_between(values[0], values[1], fields=changed)
        if reason is not None:
            changes["status"] = {
                "from": DgDeclarationStatus.FINAL.value,
                "to": DgDeclarationStatus.DRAFT.value,
            }
            summary = T["audit_reopened"].format(reason=reason)
        else:
            summary = T["audit_updated"].format(fields=", ".join(_label(f) for f in changed))
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            summary=summary[:500],
            changes=changes,
        )
        payload: dict[str, Any] = {
            "ref": shipment.ref,
            "fields": changed + (["status"] if reason is not None else []),
            "version": version,
        }
        if reason is not None:
            payload["revision_reason"] = reason
            payload["status"] = DgDeclarationStatus.DRAFT.value
        await self._r.events.append(
            self._ctx, type=EVENT, subject_type=SUBJECT, subject_id=shipment.id, payload=payload
        )

    async def _shipment(self, shipment_id: uuid.UUID) -> Shipment:
        shipment = await self._r.shipments.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        return shipment

    async def _ensure(self, shipment_id: uuid.UUID, *, lock: bool = False) -> DgDeclaration:
        return await self._declarations.ensure(
            shipment_id, tenant_id=self._ctx.tenant_id, actor_id=self._ctx.actor_id, lock=lock
        )

    async def _dg_lines(self, shipment: Shipment) -> list[_DgLine]:
        """The shipment's lines whose live product is DG and has DG data, with that data read
        fresh from the product; 409 `no_dg_lines` when there is none."""
        rows = await self._r.shipments.lines.for_shipment(shipment.id)
        products = await self._r.lookups.products([r.product_id for r in rows if r.product_id])
        infos = await self._declarations.dg_info([p.id for p in products.values() if p.is_dg])
        containers = await self._r.shipments.containers.for_shipment(shipment.id)
        contents = await self._r.shipments.contents.for_containers([c.id for c in containers])
        holding = containers_by_line(contents)
        out: list[_DgLine] = []
        for row in rows:
            product = products.get(row.product_id) if row.product_id else None
            info = infos.get(product.id) if product is not None and product.is_dg else None
            if product is None or info is None:
                continue
            gross = (
                kg(row.gross_weight, row.weight_unit)
                if row.gross_weight is not None and row.weight_unit
                else None
            )
            out.append(
                _DgLine(
                    read=DgDeclarationLine(
                        line_id=row.id,
                        line_no=row.line_no,
                        product_id=product.id,
                        un_number=info.un_number,
                        proper_shipping_name=info.proper_shipping_name,
                        # What a person added is read from the row by `_read`.
                        technical_name=None,
                        imdg_class=info.imdg_class,
                        subsidiary_risks=list(info.subsidiary_risks),
                        packing_group=info.packing_group,
                        flash_point_c=info.flash_point_c,
                        ems=info.ems,
                        marine_pollutant=info.marine_pollutant,
                        limited_quantity=False,
                        packages_count=row.packages_count,
                        package_type=row.package_type,
                        net_quantity=None,
                        net_quantity_unit=None,
                        gross_weight_kg=gross,
                        container_ids=list(holding.get(row.id, [])),
                    ),
                    printed=PrintedLine(row.id, row.line_no, info.proper_shipping_name),
                )
            )
        if not out:
            raise ConflictError(T["no_dg_lines"], details={"code": "no_dg_lines"})
        return out

    def _read(self, row: DgDeclaration, lines: list[_DgLine]) -> DgDeclarationRead:
        """The declaration with the lines' details as stored now (after a write, the row's)."""
        details = dict(row.line_details)
        read_lines = []
        for line in lines:
            d = details_of(details, line.read.line_id)
            quantity = d.get("net_quantity")
            read_lines.append(
                line.read.model_copy(
                    update={
                        "technical_name": d.get("technical_name"),
                        "limited_quantity": bool(d.get("limited_quantity")),
                        "net_quantity": Decimal(str(quantity)) if quantity is not None else None,
                        "net_quantity_unit": d.get("net_quantity_unit"),
                    }
                )
            )
        header = header_of(row)
        nos = [
            (line.line_no, line.technical_name)
            for line in read_lines
            if is_nos(line.proper_shipping_name)
        ]
        return DgDeclarationRead(
            shipment_id=row.shipment_id,
            version=row.version,
            status=DgDeclarationStatus(row.status),
            lines=read_lines,
            signed_at=row.signed_at,
            document_id=row.document_id,
            generated_document_id=row.generated_document_id,
            doc_number=row.doc_number,
            approval_id=None,
            finalized_at=row.finalized_at,
            updated_at=row.updated_at,
            missing=missing_fields(header, nos),
            **header,
        )
