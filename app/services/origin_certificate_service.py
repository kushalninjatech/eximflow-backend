"""Certificates of origin per shipment (ADR 0359; DOC-14, PRN-12).

A certificate of origin is recorded on the shipment it covers: non-preferential (a chamber of
commerce certifies origin) or preferential (issued under a trade agreement, so the buyer pays less
duty). The form comes from the exporting country's pack when the pack lists forms
(`app/packs/origin.py`); with none listed, any named form is accepted, never an invented one. The
person states each line's origin (defaulted from the line, then its product) and, for a
preferential certificate, the agreement's origin criterion; determining origin is E06's.

Lifecycle: `draft -> applied -> issued`, `applied -> rejected` (reason), anything not issued ->
`cancelled` (reason). Issuing needs the certificate number and date, locks the form and lines, and
satisfies the shipment's certificate-of-origin requirement (the requirements hook reads issued
certificates; the shipment's tracks are re-derived through the coordinator). Every write is
audited and emits an `origin_certificate.*` event on the shipment; writes to a certificate take
`If-Match`, and a wrong status is refused before a stale version.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.models.origin_certificate import (
    ORIGIN_TRANSITIONS,
    OriginCertificate,
    OriginCertificateLine,
    OriginCertificateStatus,
)
from app.models.shipment import Shipment
from app.packs.origin import (  # --- #685 open_form_list
    OriginFormSpec,
    OriginKind,
    find_form,
    open_form_list,
    origin_forms,
    placeholders,
)
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.origin import OriginWorksheetRepository  # --- #686
from app.repositories.origin_certificate import (
    CertificateLineView,
    OriginCertificateLineRepository,
    OriginCertificateLookups,
    OriginCertificateRepository,
)
from app.schemas.origin_certificate import (
    OriginCertificateCreate,
    OriginCertificateLineIn,
    OriginCertificateLineRead,
    OriginCertificateRead,
    OriginCertificateToCancelled,
    OriginCertificateTransition,
    OriginCertificateUpdate,
    ToApplied,
    ToIssued,
    ToRejected,
)
from app.schemas.origin_certificate import OriginFormSpec as OriginFormSpecRead

T = copy.ORIGIN_CERTIFICATES
SUBJECT = "shipment"
# The document type an issued certificate is uploaded as (migration 0440).
ISSUED_DOCUMENT_TYPE = "COO_CERT"
# Requirement codes an issued certificate satisfies (ADR 0359): every certificate of origin is one;
# a preferential one is also the preferential certificate.
COO_CODE = "COO"
COO_PREF_CODE = "COO_PREF"
# Fields that change only while the certificate is a draft.
FORM_FIELDS = frozenset(
    {
        "kind",
        "form_code",
        "form_name",
        "agreement_code",
        "issuing_body_party_id",
        "exporting_country",
        "importing_country",
        "lines",
    }
)
# Fields a PATCH may not set to null.
REQUIRED_FIELDS = {
    "kind": "Kind",
    "form_code": "Form code",
    "form_name": "Form name",
    "exporting_country": "Exporting country",
    "importing_country": "Importing country",
    "lines": "Lines",
}

type FormsFor = Callable[[str | None, str | None], tuple[OriginFormSpec, ...]]


class ShipmentFacts(Protocol):
    """Tells the shipment coordinator that facts its tracks derive from changed (ADR 0071)."""

    async def facts_changed(self, shipment_id: uuid.UUID | None) -> None: ...


@dataclass(frozen=True)
class OriginCertificateRepositories:
    certificates: OriginCertificateRepository
    lines: OriginCertificateLineRepository
    lookups: OriginCertificateLookups
    audit: AuditRepository
    events: EventRepository


def satisfied_codes(kind: str) -> tuple[str, ...]:
    """The requirement codes an issued certificate of this kind satisfies."""
    if kind == OriginKind.PREFERENTIAL.value:
        return (COO_CODE, COO_PREF_CODE)
    return (COO_CODE,)


def _unprocessable(code: str, **values: object) -> UnprocessableError:
    return UnprocessableError(T[code].format(**values), details={"code": code, **values})


def _conflict(code: str, **values: object) -> ConflictError:
    return ConflictError(T[code].format(**values), details={"code": code, **values})


def _snapshot(
    c: OriginCertificate, lines: Sequence[OriginCertificateLine | CertificateLineView]
) -> dict[str, Any]:
    """The certificate as audit changes compare it (JSON values)."""
    return {
        "kind": c.kind,
        "form_code": c.form_code,
        "form_name": c.form_name,
        "agreement_code": c.agreement_code,
        "issuing_body_party_id": str(c.issuing_body_party_id) if c.issuing_body_party_id else None,
        "exporting_country": c.exporting_country,
        "importing_country": c.importing_country,
        "status": c.status,
        "applied_on": c.applied_on.isoformat() if c.applied_on else None,
        "application_ref": c.application_ref,
        "certificate_no": c.certificate_no,
        "issued_on": c.issued_on.isoformat() if c.issued_on else None,
        "issued_document_id": str(c.issued_document_id) if c.issued_document_id else None,
        "reason": c.reason,
        "worksheet_ref": c.worksheet_ref,
        "lines": sorted(
            [
                {
                    "shipment_line_id": str(line.shipment_line_id),
                    "origin_country": line.origin_country,
                    "origin_criterion": line.origin_criterion,
                }
                for line in lines
            ],
            key=lambda x: str(x["shipment_line_id"]),
        ),
    }


@dataclass(frozen=True)
class _Form:
    """A certificate's form-level state, whether new (create) or merged (update)."""

    kind: OriginKind
    form_code: str
    form_name: str
    agreement_code: str | None
    issuing_body_party_id: uuid.UUID | None
    exporting_country: str
    importing_country: str
    lines: Sequence[OriginCertificateLineIn]


class OriginCertificateService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: OriginCertificateRepositories,
        *,
        shipment_facts: ShipmentFacts | None = None,
        forms_for: FormsFor = origin_forms,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._facts = shipment_facts
        self._forms_for = forms_for

    # ------------------------------------------------------------------ reads

    async def list(self, shipment_id: uuid.UUID) -> builtins.list[OriginCertificateRead]:
        """The shipment's certificates, oldest first (a shipment rarely has more than a few)."""
        await self._shipment(shipment_id)
        return await self._reads(await self._r.certificates.for_shipment(shipment_id))

    async def forms(
        self,
        shipment_id: uuid.UUID,
        *,
        exporting_country: str | None = None,
        importing_country: str | None = None,
    ) -> builtins.list[OriginFormSpecRead]:
        """The forms the exporting country's pack lists for this pair (default: the shipment's
        origin and destination); empty when the pack lists none."""
        shipment = await self._shipment(shipment_id)
        exporting = exporting_country or shipment.origin_country
        importing = importing_country or shipment.destination_country
        return [
            OriginFormSpecRead(
                code=f.code,
                name=f.name,
                kind=f.kind,
                agreement_code=f.agreement_code,
                issuing_body_kind=f.issuing_body_kind,
                verified=f.verified,
                # --- #645 criteria and self-certification (ADR 0713)
                criteria=list(f.criteria),
                self_certified=f.self_certified,
                # --- end #645
            )
            for f in self._forms_for(exporting, importing)
        ]

    # ------------------------------------------------------------------ writes

    async def create(
        self, shipment_id: uuid.UUID, data: OriginCertificateCreate
    ) -> OriginCertificateRead:
        shipment = await self._shipment(shipment_id, live=True)
        exporting = data.exporting_country or shipment.origin_country
        if exporting is None:
            raise _unprocessable("exporting_country_required")
        form = _Form(
            kind=data.kind,
            form_code=data.form_code,
            form_name=data.form_name,
            agreement_code=data.agreement_code,
            issuing_body_party_id=data.issuing_body_party_id,
            exporting_country=exporting.upper(),
            importing_country=(data.importing_country or shipment.destination_country).upper(),
            lines=data.lines,
        )
        form, lines = await self._validated(shipment, form)
        cert = OriginCertificate(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            shipment_id=shipment.id,
            status=OriginCertificateStatus.DRAFT.value,
            worksheet_ref=data.worksheet_ref,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
            **self._form_columns(form),
        )
        await self._r.certificates.add(cert)
        await self._r.lines.replace(cert.id, self._line_rows(cert.id, lines))
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            summary=T["audit_created"].format(form=cert.form_code)[:500],
            changes=changes_between({}, _snapshot(cert, self._line_rows(cert.id, lines))),
        )
        await self._event(shipment, cert, "origin_certificate.created")
        return await self._read(cert)

    async def update(
        self,
        shipment_id: uuid.UUID,
        certificate_id: uuid.UUID,
        data: OriginCertificateUpdate,
        *,
        expected_version: int,
    ) -> OriginCertificateRead:
        shipment = await self._shipment(shipment_id, live=True)
        cert = await self._locked(shipment_id, certificate_id)
        sent = data.model_fields_set
        status = OriginCertificateStatus(cert.status)
        # Status before version: a stale ETag on a locked certificate still gets the 409.
        if status is OriginCertificateStatus.CANCELLED:
            raise _conflict("certificate_cancelled")
        if sent & FORM_FIELDS:
            if status is OriginCertificateStatus.ISSUED:
                raise _conflict("certificate_issued_locked")
            if status is not OriginCertificateStatus.DRAFT:
                raise _conflict("certificate_not_draft")
        ensure_version(expected_version, cert.version)
        for name in sorted(sent & REQUIRED_FIELDS.keys()):
            if getattr(data, name) is None:
                raise _unprocessable("field_required", field=REQUIRED_FIELDS[name])

        current = await self._r.lines.views([cert.id])
        before = _snapshot(cert, current)
        new_lines: builtins.list[OriginCertificateLine] | None = None
        if sent & FORM_FIELDS:
            form, lines = await self._validated(shipment, self._merged(cert, current, data, sent))
            for key, value in self._form_columns(form).items():
                setattr(cert, key, value)
            was = {v.shipment_line_id: v.origin_criterion for v in current}  # --- #686
            if (
                "lines" in sent
                or "kind" in sent
                # The criteria worked out for the new form (spelling, worksheet prefill) are kept.
                or any(was.get(line_id) != criterion for line_id, _, criterion in lines)
            ):
                new_lines = self._line_rows(cert.id, lines)
        if "worksheet_ref" in sent:
            cert.worksheet_ref = data.worksheet_ref
        after = _snapshot(cert, new_lines if new_lines is not None else current)
        changes = changes_between(before, after)
        if not changes:
            return await self._read(cert)
        if new_lines is not None:
            await self._r.lines.replace(cert.id, new_lines)
        cert.version += 1
        cert.updated_by = self._ctx.actor_id
        await self._r.certificates.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            summary=T["audit_updated"].format(form=cert.form_code)[:500],
            changes=changes,
        )
        await self._event(shipment, cert, "origin_certificate.updated", fields=sorted(changes))
        return await self._read(cert)

    async def transition(
        self,
        shipment_id: uuid.UUID,
        certificate_id: uuid.UUID,
        data: OriginCertificateTransition,
        *,
        expected_version: int,
    ) -> OriginCertificateRead:
        shipment = await self._shipment(shipment_id, live=True)
        cert = await self._locked(shipment_id, certificate_id)
        status = OriginCertificateStatus(cert.status)
        to = OriginCertificateStatus(data.to)
        if to not in ORIGIN_TRANSITIONS[status]:
            raise _conflict(
                "certificate_transition_invalid",
                status=copy.ORIGIN_CERTIFICATE_STATUS_LABELS[status.value],
                to=copy.ORIGIN_CERTIFICATE_STATUS_LABELS[to.value],
            )
        ensure_version(expected_version, cert.version)
        current = await self._r.lines.views([cert.id])
        before = _snapshot(cert, current)
        match data:
            case ToApplied():
                cert.applied_on = data.applied_on
                cert.application_ref = data.application_ref
            case ToIssued():
                if cert.applied_on is not None and data.issued_on < cert.applied_on:
                    raise _unprocessable(
                        "issued_before_applied", applied_on=cert.applied_on.isoformat()
                    )
                if data.issued_document_id is not None:
                    await self._check_issued_document(shipment, data.issued_document_id)
                cert.certificate_no = data.certificate_no
                cert.issued_on = data.issued_on
                cert.issued_document_id = data.issued_document_id
            case ToRejected() | OriginCertificateToCancelled():
                cert.reason = data.reason
        cert.status = to.value
        cert.version += 1
        cert.updated_by = self._ctx.actor_id
        await self._r.certificates.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            summary=T["audit_transition"]
            .format(form=cert.form_code, status=copy.ORIGIN_CERTIFICATE_STATUS_LABELS[to.value])
            .strip()[:500],
            changes=changes_between(before, _snapshot(cert, current)),
        )
        await self._event(
            shipment, cert, f"origin_certificate.{to.value}", **{"from": status.value}
        )
        if to is OriginCertificateStatus.ISSUED and self._facts is not None:
            # The certificate now satisfies the shipment's CoO requirement: re-derive its tracks.
            await self._facts.facts_changed(shipment.id)
        return await self._read(cert)

    # ------------------------------------------------------------------ steps

    async def _shipment(self, shipment_id: uuid.UUID, *, live: bool = False) -> Shipment:
        shipment = await self._r.lookups.shipment(shipment_id, live=live)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        return shipment

    async def _locked(self, shipment_id: uuid.UUID, certificate_id: uuid.UUID) -> OriginCertificate:
        cert = await self._r.certificates.get_for_shipment(shipment_id, certificate_id, lock=True)
        if cert is None:
            raise NotFoundError(T["not_found"])
        return cert

    @staticmethod
    def _form_columns(form: _Form) -> dict[str, Any]:
        return {
            "kind": form.kind.value,
            "form_code": form.form_code,
            "form_name": form.form_name,
            "agreement_code": form.agreement_code,
            "issuing_body_party_id": form.issuing_body_party_id,
            "exporting_country": form.exporting_country,
            "importing_country": form.importing_country,
        }

    @staticmethod
    def _merged(
        cert: OriginCertificate,
        current: Sequence[CertificateLineView],
        data: OriginCertificateUpdate,
        sent: set[str],
    ) -> _Form:
        """The certificate's form as it will be: what was sent over what it is."""

        def pick(name: str, now: Any) -> Any:
            return getattr(data, name) if name in sent else now

        lines = (
            data.lines
            if "lines" in sent and data.lines is not None
            else [
                OriginCertificateLineIn(
                    shipment_line_id=v.shipment_line_id,
                    origin_country=v.origin_country,
                    origin_criterion=v.origin_criterion,
                )
                for v in current
            ]
        )
        return _Form(
            kind=OriginKind(pick("kind", cert.kind)),
            form_code=pick("form_code", cert.form_code),
            form_name=pick("form_name", cert.form_name),
            agreement_code=pick("agreement_code", cert.agreement_code),
            issuing_body_party_id=pick("issuing_body_party_id", cert.issuing_body_party_id),
            exporting_country=pick("exporting_country", cert.exporting_country),
            importing_country=pick("importing_country", cert.importing_country),
            lines=lines,
        )

    async def _validated(
        self, shipment: Shipment, form: _Form
    ) -> tuple[_Form, builtins.list[tuple[uuid.UUID, str, str | None]]]:
        """Check the form against the ticket's rules (ADR 0359) and resolve each line's origin.
        Returns the form as stored (a listed form's own code and name: the pack is the source of
        truth, hard rule 9) and (shipment line id, origin country, criterion) per line, in the
        order given."""
        preferential = form.kind is OriginKind.PREFERENTIAL
        if preferential and not form.agreement_code:
            raise _unprocessable("agreement_required")
        if not preferential and form.agreement_code:
            raise _unprocessable("agreement_on_non_preferential")
        if not preferential and any(line.origin_criterion for line in form.lines):
            raise _unprocessable("criterion_on_non_preferential")
        if form.issuing_body_party_id is not None:
            party = await self._r.lookups.party(form.issuing_body_party_id)
            if (
                party is None
                or party.archived_at is not None
                or PartyRole.CERTIFYING_BODY.value not in (party.roles or [])
            ):
                raise _unprocessable(
                    "issuing_body_invalid", party_id=str(form.issuing_body_party_id)
                )
        wanted = [line.shipment_line_id for line in form.lines]
        rows = await self._r.lookups.shipment_lines(shipment.id, wanted)
        foreign = next((lid for lid in wanted if lid not in rows), None)
        if foreign is not None:
            raise _unprocessable("certificate_line_foreign", line=str(foreign))
        listed = self._forms_for(form.exporting_country, form.importing_country)
        checked: OriginFormSpec | None = None  # --- #686
        # --- #685: a list of statements on origin only stays open (ADR 0713)
        if listed and not open_form_list(listed, form.form_code, form.kind, form.agreement_code):
            spec = find_form(listed, form.form_code, form.kind, form.agreement_code)
            if spec is None:
                raise _unprocessable(
                    "form_unknown",
                    form=form.form_code,
                    kind=copy.ORIGIN_KIND_LABELS[form.kind.value],
                    exporting=form.exporting_country,
                    importing=form.importing_country,
                )
            form = replace(
                form,
                form_code=spec.code,
                form_name=spec.name,
                agreement_code=spec.agreement_code,
            )
            await _check_statement(self, shipment, form, spec, rows)  # --- #685
            checked = spec  # --- #686
        products = await self._r.lookups.product_origins(
            {r.product_id for r in rows.values() if r.product_id is not None}
        )
        out: builtins.list[tuple[uuid.UUID, str, str | None]] = []
        for line in form.lines:
            row = rows[line.shipment_line_id]
            origin = (
                line.origin_country
                or row.origin_country
                or (products.get(row.product_id) if row.product_id else None)
            )
            if not origin:
                raise _unprocessable("origin_country_required", line=row.line_no)
            out.append((row.id, origin.upper(), line.origin_criterion))
        if preferential and checked is not None and checked.criteria:  # --- #686
            out = await self._criteria(checked, form, rows, out)
        return form, out

    # --- #686 origin criteria (ADR 0713 "Draft print and criteria")
    async def _criteria(
        self,
        spec: OriginFormSpec,
        form: _Form,
        rows: Mapping[uuid.UUID, Any],
        lines: builtins.list[tuple[uuid.UUID, str, str | None]],
    ) -> builtins.list[tuple[uuid.UUID, str, str | None]]:
        """A listed form with criteria accepts only those (stored as the form spells them), and
        a line without one gets it from the product's confirmed worksheet under the certificate's
        agreement, when that worksheet is valid today and its rule maps to one of the form's
        criteria; otherwise the line stays empty for the person to fill."""
        by_case = {c.casefold(): c for c in spec.criteria}
        out: builtins.list[tuple[uuid.UUID, str, str | None]] = []
        empty: builtins.list[int] = []
        for i, (line_id, origin, criterion) in enumerate(lines):
            if criterion is not None:
                stored = _known_criterion(by_case, criterion)
                if stored is None:
                    line_no = rows[line_id].line_no
                    raise UnprocessableError(
                        T["origin_criterion_unknown"].format(
                            line_no=line_no,
                            criterion=criterion,
                            allowed=", ".join(spec.criteria),
                        ),
                        details={
                            "code": "origin_criterion_unknown",
                            "line_no": line_no,
                            "criterion": criterion,
                            "allowed": builtins.list(spec.criteria),
                        },
                    )
                criterion = stored
            else:
                empty.append(i)
            out.append((line_id, origin, criterion))
        rules = dict(spec.criterion_for_rule)
        if empty and rules and form.agreement_code:
            products = {rows[out[i][0]].product_id for i in empty} - {None}
            sheets = await OriginWorksheetRepository(self._r.lookups.db).confirmed_for(
                products, form.agreement_code, clock.now().date()
            )
            for i in empty:
                line_id, origin, _ = out[i]
                sheet = sheets.get(rows[line_id].product_id)
                mapped = rules.get(str(sheet.result.get("rule"))) if sheet is not None else None
                if mapped is not None:
                    out[i] = (line_id, origin, mapped)
        return out

    # --- end #686

    def _line_rows(
        self,
        certificate_id: uuid.UUID,
        lines: Sequence[tuple[uuid.UUID, str, str | None]],
    ) -> builtins.list[OriginCertificateLine]:
        return [
            OriginCertificateLine(
                certificate_id=certificate_id,
                shipment_line_id=line_id,
                tenant_id=self._ctx.tenant_id,
                origin_country=origin,
                origin_criterion=criterion,
            )
            for line_id, origin, criterion in lines
        ]

    async def _check_issued_document(self, shipment: Shipment, document_id: uuid.UUID) -> None:
        doc = await self._r.lookups.document(document_id)
        if (
            doc is None
            or doc.archived_at is not None
            or doc.document_type_code != ISSUED_DOCUMENT_TYPE
            or doc.shipment_id != shipment.id
        ):
            raise _unprocessable("issued_document_invalid", document_id=str(document_id))

    async def _event(
        self, shipment: Shipment, cert: OriginCertificate, type_: str, **extra: Any
    ) -> None:
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            payload={
                "ref": shipment.ref,
                "certificate_id": str(cert.id),
                "form_code": cert.form_code,
                "kind": cert.kind,
                "status": cert.status,
                **extra,
            },
        )

    async def _read(self, cert: OriginCertificate) -> OriginCertificateRead:
        await self._r.certificates.refresh(cert)
        return (await self._reads([cert]))[0]

    async def _reads(
        self, rows: Sequence[OriginCertificate]
    ) -> builtins.list[OriginCertificateRead]:
        views = await self._r.lines.views([c.id for c in rows])
        by_cert: dict[uuid.UUID, builtins.list[CertificateLineView]] = {}
        for v in views:
            by_cert.setdefault(v.certificate_id, []).append(v)
        names: Mapping[uuid.UUID, str] = await self._r.lookups.party_names(
            {c.issuing_body_party_id for c in rows if c.issuing_body_party_id is not None}
        )
        return [
            OriginCertificateRead(
                id=c.id,
                shipment_id=c.shipment_id,
                kind=OriginKind(c.kind),
                form_code=c.form_code,
                form_name=c.form_name,
                agreement_code=c.agreement_code,
                issuing_body_party_id=c.issuing_body_party_id,
                issuing_body_name=names.get(c.issuing_body_party_id)
                if c.issuing_body_party_id
                else None,
                exporting_country=c.exporting_country,
                importing_country=c.importing_country,
                status=OriginCertificateStatus(c.status),
                applied_on=c.applied_on,
                application_ref=c.application_ref,
                certificate_no=c.certificate_no,
                issued_on=c.issued_on,
                issued_document_id=c.issued_document_id,
                reason=c.reason,
                worksheet_ref=c.worksheet_ref,
                lines=[
                    OriginCertificateLineRead(
                        shipment_line_id=v.shipment_line_id,
                        line_no=v.line_no,
                        description=v.description,
                        hs_code=v.hs_code,
                        origin_country=v.origin_country,
                        origin_criterion=v.origin_criterion,
                    )
                    for v in by_cert.get(c.id, [])
                ],
                version=c.version,
                created_at=c.created_at,
                updated_at=c.updated_at,
                archived_at=c.archived_at,
            )
            for c in rows
        ]


# --- #685 REX statements: a statement on origin needs the exporting entity's live REX number and a
# criterion on every line (ADR 0713 "REX statements on origin").
REX_TYPE = "REX"


async def _check_statement(
    service: OriginCertificateService,
    shipment: Shipment,
    form: _Form,
    spec: OriginFormSpec,
    rows: Mapping[uuid.UUID, Any],
) -> None:
    """For a self-certified form whose declaration prints `{REX}`: 422 `rex_number_required` when
    the shipment's legal entity has no `REX` registration of the exporting country in force today
    (ADR 0130: entity-scoped). When it prints `{CRITERION}`: 422 `origin_criterion_required` for
    the first line (in the order given) without a criterion. A declaration without placeholders
    (#645's self-issued forms) needs neither (ADR 0713)."""
    marks = placeholders(spec.declaration or "") if spec.self_certified else frozenset()
    if not marks:
        return
    from app.core import clock
    from app.repositories.company import CompanyRegistrationRepository

    live = await CompanyRegistrationRepository(service._r.certificates.db).live_on(
        form.exporting_country, clock.now().date(), entity_id=shipment.entity_id
    )
    if "REX" in marks and not any(r.type_code == REX_TYPE for r in live):
        raise _unprocessable("rex_number_required", form_code=spec.code)
    for line in form.lines if "CRITERION" in marks else ():
        if not line.origin_criterion:
            raise _unprocessable(
                "origin_criterion_required", line_no=rows[line.shipment_line_id].line_no
            )


# --- end #685


# --- #686 a criterion code, optionally with a qualifier after it
def _known_criterion(by_case: Mapping[str, str], criterion: str) -> str | None:
    """The form's spelling of `criterion`, or None when its code isn't the form's. A code may
    carry a qualifier after a space, kept as typed: GSP statements write "W" with the HS
    heading ("W 6109", #685)."""
    text = " ".join(criterion.split())
    exact = by_case.get(text.casefold())
    if exact is not None:
        return exact
    code, _, rest = text.partition(" ")
    known = by_case.get(code.casefold())
    return f"{known} {rest}" if known is not None and rest else None


# --- end #686
