"""Realisation certificates (India: e-BRC) imported from the issuer's data and matched to the
realisation records they prove (RLS-04; ADR 0104).

The country pack reads the file (`CertificateFormat.reader`); this service stores every
certificate, matches it with the pure matcher and completes the matched records through
`RealisationService`. Certificates that don't match wait in the list for a person, who records the
certificate step by hand with the number (that links them). Nothing is filed anywhere.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence

from app.core import copy
from app.core.constants import AuditAction
from app.core.exceptions import UnprocessableError
from app.core.ids import new_id
from app.core.payment_constants import (
    CertificateMatch,
    CertificateSource,
    CertificateStatus,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.payments import RealisationCertificate
from app.packs.base import CertificateFormat, CertificateFormatError, CertificateRow
from app.packs.registry import get_pack
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.pagination import Page
from app.schemas.payments import CertificateImportResult, CertificateIssueRead, CertificateRead
from app.services.payments.certificate_files import CertificateFileError, read_certificate_file
from app.services.payments.certificates import (
    Candidate,
    CertificateFacts,
    match_certificate,
)
from app.services.payments.money import fmt
from app.services.payments_support import pack_for
from app.services.realisation_service import RealisationService

SUBJECT = SubjectType.REALISATION_CERTIFICATE.value
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000


class CertificateService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        realisation: RealisationService,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._realisation = realisation

    async def _format(self) -> tuple[str, CertificateFormat]:
        pack = pack_for(await self._l.tenants.get(self._ctx.tenant_id))
        scheme = pack.realisation
        if scheme is None or scheme.certificate is None:
            raise UnprocessableError(
                copy.PAYMENTS["certificates_not_in_pack"],
                details={"code": "certificates_not_in_pack"},
            )
        return pack.code, scheme.certificate

    # ================================================================ import

    async def import_file(self, filename: str, data: bytes) -> CertificateImportResult:
        pack_code, fmt_ = await self._format()
        try:
            file = read_certificate_file(filename, data, max_bytes=MAX_BYTES, max_rows=MAX_ROWS)
        except CertificateFileError as err:
            if err.code == "too_large":
                key, params = "certificate_too_large", {"limit_mb": str(MAX_BYTES // 2**20)}
            elif err.code == "empty":
                key, params = "certificate_empty", {}
            else:
                key, params = "certificate_unreadable", {"detail": err.detail}
            raise UnprocessableError(
                copy.PAYMENTS[key].format(**params), details={"code": key, "reason": err.code}
            ) from err
        try:
            parsed = fmt_.reader(file.headers, file.rows)
        except CertificateFormatError as err:
            raise UnprocessableError(
                copy.PAYMENTS["certificate_columns"].format(detail=err.detail),
                details={"code": "certificate_columns", "reason": err.code},
            ) from err
        existing = await self._r.certificates.by_numbers([r.number for r in parsed.rows])
        import_id = new_id()
        created: builtins.list[RealisationCertificate] = []
        rematched: builtins.list[RealisationCertificate] = []
        duplicates = 0
        for row in parsed.rows:
            found = existing.get(row.number.upper())
            if found is not None:
                waiting = found.match_status in (
                    CertificateMatch.UNMATCHED.value,
                    CertificateMatch.AMBIGUOUS.value,
                )
                if waiting and await self._match(found):
                    rematched.append(found)
                else:
                    duplicates += 1
                continue
            certificate = await self._store(pack_code, fmt_, row, import_id)
            if certificate.status == CertificateStatus.ACTIVE.value:
                await self._match(certificate)
            created.append(certificate)
        matched = sum(
            1 for c in (*created, *rematched) if c.match_status == CertificateMatch.MATCHED.value
        )
        await self._l.events.append(
            self._ctx,
            type="certificates.imported",
            subject_type="certificate_import",
            subject_id=import_id,
            payload={
                "label": copy.PAYMENT_EVENTS["certificates.imported"],
                "format": file.format,
                "created": len(created),
                "matched": matched,
            },
        )
        for certificate in (*created, *rematched):
            await self._r.certificates.refresh(certificate)
        reads = await self._reads([*created, *rematched])
        return CertificateImportResult(
            format=file.format,
            name=fmt_.name,
            rows=len(file.rows),
            created=reads[: len(created)],
            rematched=reads[len(created) :],
            duplicates=duplicates,
            matched=matched,
            unmatched=len(created) + len(rematched) - matched,
            issues=[
                CertificateIssueRead(line_no=i.line_no, code=i.code, detail=i.detail)
                for i in parsed.issues
            ],
        )

    async def _store(
        self, pack_code: str, fmt_: CertificateFormat, row: CertificateRow, import_id: uuid.UUID
    ) -> RealisationCertificate:
        cancelled = row.status is CertificateStatus.CANCELLED
        certificate = await self._r.certificates.add(
            RealisationCertificate(
                tenant_id=self._ctx.tenant_id,
                pack_code=pack_code,
                number=row.number,
                issued_on=row.issued_on,
                status=row.status.value,
                match_status=(
                    CertificateMatch.SKIPPED if cancelled else CertificateMatch.UNMATCHED
                ).value,
                match_note="cancelled" if cancelled else None,
                bill_ref=row.bill_ref,
                declaration_ref=row.declaration_ref,
                declaration_date=row.declaration_date,
                port_code=row.port_code,
                currency=row.currency,
                realised_amount=row.amount,
                realised_on=row.realised_on,
                utilisation=row.utilisation,
                source=CertificateSource.IMPORT.value,
                import_id=import_id,
                raw=dict(row.raw),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=certificate.id,
            summary=f"{fmt_.name} {row.number} imported "
            f"({fmt(row.amount, row.currency)}, realised {row.realised_on.isoformat()})",
        )
        return certificate

    async def _match(self, certificate: RealisationCertificate) -> bool:
        facts = CertificateFacts(
            currency=certificate.currency,
            amount=certificate.realised_amount,
            declaration_ref=certificate.declaration_ref,
            declaration_date=certificate.declaration_date,
            bill_ref=certificate.bill_ref,
        )
        rows = await self._r.realisation.open_candidates(certificate.currency, facts.references)
        by_id = {record.id: record for record, _ in rows}
        outcome = match_certificate(
            facts,
            [
                Candidate(
                    id=record.id,
                    currency=record.currency,
                    amount=record.amount,
                    realised_on=record.realised_on,
                    declaration_ref=record.declaration_ref,
                    declaration_date=record.declaration_date,
                    invoice_ref=invoice_ref,
                )
                for record, invoice_ref in rows
            ],
        )
        certificate.match_status = outcome.status.value
        certificate.match_note = outcome.note
        certificate.updated_by = self._ctx.actor_id
        await self._r.certificates.flush()
        if outcome.status is not CertificateMatch.MATCHED:
            return False
        for record_id in outcome.record_ids:
            await self._realisation.complete_from_certificate(by_id[record_id], certificate)
        return True

    # ================================================================ read

    async def list(
        self,
        *,
        match_statuses: Sequence[CertificateMatch] | None,
        q: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[CertificateRead]:
        rows, next_cursor = await self._r.certificates.search(
            match_statuses=[s.value for s in match_statuses] if match_statuses else None,
            q=q,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _reads(
        self, rows: Sequence[RealisationCertificate]
    ) -> builtins.list[CertificateRead]:
        records = await self._r.realisation.ids_by_certificate([c.id for c in rows])
        out = []
        for c in rows:
            scheme = get_pack(c.pack_code).realisation
            name = scheme.certificate.name if scheme and scheme.certificate else "Certificate"
            note = copy.CERTIFICATE_MATCH_NOTES.get(c.match_note or "")
            out.append(
                CertificateRead(
                    id=c.id,
                    pack_code=c.pack_code,
                    name=name,
                    number=c.number,
                    issued_on=c.issued_on,
                    status=CertificateStatus(c.status),
                    status_label=copy.CERTIFICATE_STATUS_LABELS[c.status],
                    match_status=CertificateMatch(c.match_status),
                    match_label=copy.CERTIFICATE_MATCH_LABELS[c.match_status],
                    match_note=c.match_note,
                    match_note_label=note.format(currency=c.currency) if note else None,
                    bill_ref=c.bill_ref,
                    declaration_ref=c.declaration_ref,
                    declaration_date=c.declaration_date,
                    port_code=c.port_code,
                    currency=c.currency,
                    realised_amount=c.realised_amount,
                    realised_on=c.realised_on,
                    utilisation=c.utilisation,
                    source=CertificateSource(c.source),
                    realisation_ids=records.get(c.id, []),
                    created_at=c.created_at,
                )
            )
        return out
