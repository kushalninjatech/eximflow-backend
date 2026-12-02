"""Product certificates and safety data sheets (PRD-03f; ADR 0134).

A certificate is master data of its product: typed (Halal, GMP, ISO, REACH registration, SDS...),
with issuer, number, scope, validity, markets and its file (an uploaded document). Its status is
computed from the dates (never stored). Expiry reminders are timers at 60/30/7/0 days before
expiry, 09:00 in the workspace's time zone; each raises a task on the certificate and an event.
Changing the expiry schedules new reminders (old ones find the date changed and do nothing);
archiving cancels them.

The list carries a status per certificate type, from every live certificate of the product: the
best one (the longest-valid among those valid today; else the newest).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import date
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, TimerStatus
from app.core.diff import changes_between
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.quality_constants import (
    CERTIFICATE_EXPIRY_TIMER,
    CERTIFICATE_REMINDER_DAYS,
    CERTIFICATE_SUBJECT,
    REQUIREMENT_CODES,
    CertificateStatus,
    CertificateType,
)
from app.models.quality import ProductCertificate
from app.repositories.identity import TenantRepository
from app.repositories.quality import QualityRepositories
from app.repositories.reliability import TimerRepository
from app.schemas.quality import (
    CertificateCreate,
    CertificatePage,
    CertificateRead,
    CertificateTypeStatus,
    CertificateUpdate,
)
from app.services.product_records import ProductRecords
from app.services.quality.certificates import (
    certificate_status,
    reminder_due,
    reminder_key,
    zone,
)
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

_FIELDS = (
    "name",
    "number",
    "issuer_party_id",
    "issuer_name",
    "scope",
    "issued_on",
    "valid_from",
    "valid_to",
    "markets",
    "revision",
    "language",
    "document_id",
    "notes",
)
# The best certificate of a type first: valid today before anything else, then the one that
# lasts longest.
_STATUS_RANK = {
    CertificateStatus.ACTIVE: 0,
    CertificateStatus.EXPIRING: 0,
    CertificateStatus.NOT_YET_VALID: 1,
    CertificateStatus.EXPIRED: 2,
}


class ProductCertificateService:
    def __init__(
        self,
        records: ProductRecords,
        repos: QualityRepositories,
        timers: TimerRepository,
        tenants: TenantRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._p = records
        self._r = repos
        self._timers = timers
        self._tenants = tenants
        self._ctx = records.ctx
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        product_id: uuid.UUID,
        *,
        certificate_type: CertificateType | None = None,
        expires_before: date | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> CertificatePage:
        ensure_can_see_archived(self._permissions, include_archived)
        await self._p.product(product_id)
        rows, next_cursor = await self._r.certificates.search(
            product_id,
            certificate_type=certificate_type.value if certificate_type else None,
            expires_before=expires_before,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        today = clock.now().date()
        reads = await self._reads(rows, today)
        live = await self._r.certificates.live_for_product(product_id)
        return CertificatePage(
            items=reads, next_cursor=next_cursor, summary=self._summary(live, today)
        )

    async def get(self, product_id: uuid.UUID, certificate_id: uuid.UUID) -> CertificateRead:
        await self._p.product(product_id)
        cert = await self._certificate(product_id, certificate_id)
        return (await self._reads([cert], clock.now().date()))[0]

    # ---------------------------------------------------------------- writes

    async def create(self, product_id: uuid.UUID, data: CertificateCreate) -> CertificateRead:
        product = await self._p.product(product_id, lock=True, write=True)
        values = data.model_dump(exclude={"certificate_type"})
        values["name"] = data.name or copy.CERTIFICATE_TYPE_LABELS[data.certificate_type.value]
        values["markets"] = sorted(set(data.markets))
        await self._check_links(values)
        cert = await self._r.certificates.add(
            ProductCertificate(
                tenant_id=self._ctx.tenant_id,
                product_id=product.id,
                certificate_type=data.certificate_type.value,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        await self._r.certificates.refresh(cert)
        await self._schedule_reminders(cert)
        await self._p.record(
            product,
            action=AuditAction.CREATE,
            summary=copy.QUALITY["certificate_added"].format(name=cert.name, sku=product.sku),
            changes={
                f"certificate.{cert.id}.{k}": v
                for k, v in changes_between({}, self._audit_view(cert)).items()
            },
            event="product.certificate_added",
            payload={"certificate_id": str(cert.id), "type": cert.certificate_type},
        )
        return (await self._reads([cert], clock.now().date()))[0]

    async def update(
        self,
        product_id: uuid.UUID,
        certificate_id: uuid.UUID,
        data: CertificateUpdate,
        *,
        expected_version: int,
    ) -> CertificateRead:
        product = await self._p.product(product_id, lock=True, write=True)
        cert = await self._certificate(product_id, certificate_id, lock=True)
        ensure_not_archived(cert.archived_at)
        ensure_version(expected_version, cert.version)
        sent = data.model_dump(exclude_unset=True)
        if "markets" in sent and sent["markets"] is not None:
            sent["markets"] = sorted(set(sent["markets"]))
        if sent.get("name", "") is None:
            sent.pop("name")  # a certificate always has a name
        await self._check_links(sent)
        merged = {f: sent.get(f, getattr(cert, f)) for f in ("valid_from", "valid_to")}
        if (
            merged["valid_from"]
            and merged["valid_to"]
            and merged["valid_from"] > merged["valid_to"]
        ):
            raise UnprocessableError(
                copy.QUALITY["certificate_validity_order"], details={"code": "validity_order"}
            )
        before = self._audit_view(cert)
        for field, value in sent.items():
            setattr(cert, field, value if field != "markets" or value is not None else [])
        cert.version += 1
        cert.updated_by = self._ctx.actor_id
        await self._r.certificates.flush()
        await self._r.certificates.refresh(cert)
        diff = changes_between(before, self._audit_view(cert))
        if "valid_to" in diff:
            await self._schedule_reminders(cert)
        if diff:
            await self._p.record(
                product,
                summary=copy.QUALITY["certificate_updated"].format(name=cert.name, sku=product.sku),
                changes={f"certificate.{cert.id}.{k}": v for k, v in diff.items()},
                event="product.certificate_updated",
                payload={"certificate_id": str(cert.id), "fields": sorted(diff)},
            )
        return (await self._reads([cert], clock.now().date()))[0]

    async def archive(
        self, product_id: uuid.UUID, certificate_id: uuid.UUID, *, expected_version: int
    ) -> None:
        product = await self._p.product(product_id, lock=True, write=True)
        cert = await self._certificate(product_id, certificate_id, lock=True)
        ensure_not_archived(cert.archived_at)
        ensure_version(expected_version, cert.version)
        at = clock.now()
        cert.archived_at = at
        cert.version += 1
        cert.updated_by = self._ctx.actor_id
        await self._r.certificates.flush()
        await self._timers.cancel_for_subject(CERTIFICATE_SUBJECT, cert.id)
        await self._p.record(
            product,
            action=AuditAction.ARCHIVE,
            summary=copy.QUALITY["certificate_archived"].format(name=cert.name, sku=product.sku),
            changes={f"certificate.{cert.id}.archived_at": {"from": None, "to": jsonable(at)}},
            event="product.certificate_archived",
            payload={"certificate_id": str(cert.id), "type": cert.certificate_type},
        )

    # ---------------------------------------------------------------- reminders

    async def _schedule_reminders(self, cert: ProductCertificate) -> None:
        """Timers at 60/30/7/0 days before expiry (those still ahead); an expiry already reached
        reminds now. Dedupe keys carry the date, so a changed date never double-schedules."""
        if cert.valid_to is None or cert.archived_at is not None:
            return
        tenant = await self._tenants.get(self._ctx.tenant_id)
        tz = zone(tenant.timezone if tenant else None)
        now = clock.now()
        scheduled = 0
        for offset in CERTIFICATE_REMINDER_DAYS:
            due = reminder_due(cert.valid_to, offset, tz)
            if due <= now:
                continue
            payload = {"offset": offset, "valid_to": cert.valid_to.isoformat()}
            timer = await self._timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=CERTIFICATE_EXPIRY_TIMER,
                subject_type=CERTIFICATE_SUBJECT,
                subject_id=cert.id,
                due_at=due,
                payload=payload,
                dedupe_key=reminder_key(cert.id, cert.valid_to, offset),
                rearm=True,
            )
            if timer.status == TimerStatus.PENDING.value:
                scheduled += 1
        if scheduled == 0:
            await self._timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=CERTIFICATE_EXPIRY_TIMER,
                subject_type=CERTIFICATE_SUBJECT,
                subject_id=cert.id,
                due_at=now,
                payload={"offset": 0, "valid_to": cert.valid_to.isoformat()},
                dedupe_key=reminder_key(cert.id, cert.valid_to, 0),
            )

    # ---------------------------------------------------------------- helpers

    async def _certificate(
        self, product_id: uuid.UUID, certificate_id: uuid.UUID, *, lock: bool = False
    ) -> ProductCertificate:
        cert = await self._r.certificates.get_for_product(product_id, certificate_id, lock=lock)
        if cert is None:
            raise NotFoundError(
                copy.QUALITY["certificate_not_found"],
                context={"certificate_id": str(certificate_id)},
            )
        return cert

    async def _check_links(self, values: dict[str, Any]) -> None:
        issuer = values.get("issuer_party_id")
        if issuer is not None and issuer not in await self._r.lookups.parties([issuer]):
            raise UnprocessableError(
                copy.QUALITY["certificate_issuer_not_found"], details={"code": "issuer_not_found"}
            )
        document = values.get("document_id")
        if document is not None:
            found = await self._r.lookups.documents([document])
            if document not in found or found[document].archived_at is not None:
                raise UnprocessableError(
                    copy.QUALITY["certificate_document_not_found"],
                    details={"code": "document_not_found"},
                )

    async def _reads(
        self, rows: builtins.list[ProductCertificate], today: date
    ) -> builtins.list[CertificateRead]:
        documents = await self._r.lookups.documents(
            [r.document_id for r in rows if r.document_id is not None]
        )
        issuers = await self._r.lookups.parties(
            [r.issuer_party_id for r in rows if r.issuer_party_id is not None]
        )
        out: builtins.list[CertificateRead] = []
        for c in rows:
            status, days = certificate_status(c.valid_from, c.valid_to, today)
            doc = documents.get(c.document_id) if c.document_id else None
            issuer = issuers.get(c.issuer_party_id) if c.issuer_party_id else None
            out.append(
                CertificateRead(
                    id=c.id,
                    product_id=c.product_id,
                    certificate_type=CertificateType(c.certificate_type),
                    type_label=copy.CERTIFICATE_TYPE_LABELS[c.certificate_type],
                    name=c.name,
                    number=c.number,
                    issuer_party_id=c.issuer_party_id,
                    issuer_name=c.issuer_name or (issuer.name if issuer else None),
                    scope=c.scope,
                    issued_on=c.issued_on,
                    valid_from=c.valid_from,
                    valid_to=c.valid_to,
                    status=status,
                    status_label=copy.PRODUCT_CERTIFICATE_STATUS_LABELS[status.value],
                    days_to_expiry=days,
                    markets=list(c.markets),
                    revision=c.revision,
                    language=c.language,
                    document_id=c.document_id,
                    document_filename=doc.original_filename if doc else None,
                    requirement_codes=list(REQUIREMENT_CODES[CertificateType(c.certificate_type)]),
                    notes=c.notes,
                    version=c.version,
                    archived_at=c.archived_at,
                    created_at=c.created_at,
                    updated_at=c.updated_at,
                )
            )
        return out

    @staticmethod
    def _summary(
        rows: builtins.list[ProductCertificate], today: date
    ) -> builtins.list[CertificateTypeStatus]:
        best: dict[
            str, tuple[tuple[int, int, str], ProductCertificate, CertificateStatus, int | None]
        ]
        best = {}
        for c in rows:
            status, days = certificate_status(c.valid_from, c.valid_to, today)
            lasting = (c.valid_to or date.max).toordinal()
            key = (_STATUS_RANK[status], -lasting, str(c.id))
            held = best.get(c.certificate_type)
            if held is None or key < held[0]:
                best[c.certificate_type] = (key, c, status, days)
        return [
            CertificateTypeStatus(
                certificate_type=CertificateType(kind),
                type_label=copy.CERTIFICATE_TYPE_LABELS[kind],
                status=status,
                status_label=copy.PRODUCT_CERTIFICATE_STATUS_LABELS[status.value],
                certificate_id=c.id,
                valid_to=c.valid_to,
                days_to_expiry=days,
            )
            for kind, (_, c, status, days) in sorted(best.items())
        ]

    @staticmethod
    def _audit_view(cert: ProductCertificate) -> dict[str, Any]:
        return {f: jsonable(getattr(cert, f)) for f in _FIELDS}
