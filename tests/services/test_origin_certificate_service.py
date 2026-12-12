"""Certificates of origin, hermetic (#317, ADR 0359): the service on in-memory fakes, the pack
contract, the requirement codes and the CoO data sheet template."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.compose_constants import ComposeDocType
from app.core.constants import ActorType
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.tenancy import TenantContext
from app.models.origin_certificate import (
    ORIGIN_TRANSITIONS,
    OriginCertificate,
    OriginCertificateLine,
    OriginCertificateStatus,
)
from app.packs import origin
from app.packs.origin import (
    GLOBAL_PACK,
    OriginFormSpec,
    OriginKind,
    find_form,
    no_origin_forms,
    origin_forms,
    provider_for,
    register_origin_forms,
)
from app.repositories.origin_certificate import CertificateLineView
from app.schemas.origin_certificate import (
    OriginCertificateCreate,
    OriginCertificateToCancelled,
    OriginCertificateUpdate,
    ToApplied,
    ToIssued,
    ToRejected,
)
from app.services.compose.context import (
    OriginCertificateLineSnap,
    OriginCertificateSnap,
    build_view,
)
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from app.services.origin_certificate_service import (
    OriginCertificateRepositories,
    OriginCertificateService,
    satisfied_codes,
)

TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

# ---------------------------------------------------------------- fakes


@dataclass
class World:
    shipment: Any
    other_shipment: Any
    lines: dict[uuid.UUID, Any]
    parties: dict[uuid.UUID, Any]
    documents: dict[uuid.UUID, Any]
    product_origins: dict[uuid.UUID, str]
    certs: dict[uuid.UUID, OriginCertificate] = field(default_factory=dict)
    cert_lines: list[OriginCertificateLine] = field(default_factory=list)
    audits: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    facts_changed: list[uuid.UUID] = field(default_factory=list)


class FakeCertificates:
    def __init__(self, w: World) -> None:
        self.w = w

    async def add(self, obj: OriginCertificate) -> OriginCertificate:
        obj.created_at = obj.created_at or NOW
        obj.updated_at = obj.updated_at or NOW
        self.w.certs[obj.id] = obj
        return obj

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: OriginCertificate) -> None:
        obj.updated_at = NOW

    async def for_shipment(self, shipment_id: uuid.UUID) -> list[OriginCertificate]:
        return [c for c in self.w.certs.values() if c.shipment_id == shipment_id]

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, certificate_id: uuid.UUID, *, lock: bool = False
    ) -> OriginCertificate | None:
        c = self.w.certs.get(certificate_id)
        return c if c is not None and c.shipment_id == shipment_id else None


class FakeLines:
    def __init__(self, w: World) -> None:
        self.w = w

    async def views(self, certificate_ids: Collection[uuid.UUID]) -> list[CertificateLineView]:
        out = [
            CertificateLineView(
                certificate_id=x.certificate_id,
                shipment_line_id=x.shipment_line_id,
                line_no=self.w.lines[x.shipment_line_id].line_no,
                description=self.w.lines[x.shipment_line_id].description,
                hs_code=self.w.lines[x.shipment_line_id].hs_code,
                origin_country=x.origin_country,
                origin_criterion=x.origin_criterion,
            )
            for x in self.w.cert_lines
            if x.certificate_id in certificate_ids
        ]
        return sorted(out, key=lambda v: v.line_no)

    async def replace(
        self, certificate_id: uuid.UUID, lines: Sequence[OriginCertificateLine]
    ) -> None:
        self.w.cert_lines = [x for x in self.w.cert_lines if x.certificate_id != certificate_id]
        self.w.cert_lines.extend(lines)


class FakeLookups:
    def __init__(self, w: World) -> None:
        self.w = w

    async def shipment(self, shipment_id: uuid.UUID, *, live: bool = False) -> Any:
        for s in (self.w.shipment, self.w.other_shipment):
            if s.id == shipment_id and not (live and s.archived_at is not None):
                return s
        return None

    async def shipment_lines(
        self, shipment_id: uuid.UUID, line_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, Any]:
        return {
            i: self.w.lines[i]
            for i in line_ids
            if i in self.w.lines and self.w.lines[i].shipment_id == shipment_id
        }

    async def product_origins(self, product_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {p: o for p, o in self.w.product_origins.items() if p in product_ids}

    async def party(self, party_id: uuid.UUID) -> Any:
        return self.w.parties.get(party_id)

    async def party_names(self, party_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {p: self.w.parties[p].legal_name for p in party_ids if p in self.w.parties}

    async def document(self, document_id: uuid.UUID) -> Any:
        return self.w.documents.get(document_id)


class FakeAudit:
    def __init__(self, w: World) -> None:
        self.w = w

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.w.audits.append(kw)


class FakeEvents:
    def __init__(self, w: World) -> None:
        self.w = w

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.w.events.append(kw)


class FakeFacts:
    def __init__(self, w: World) -> None:
        self.w = w

    async def facts_changed(self, shipment_id: uuid.UUID | None) -> None:
        assert shipment_id is not None
        self.w.facts_changed.append(shipment_id)


def _shipment(**kw: Any) -> Any:
    base = {
        "id": uuid.uuid4(),
        "ref": "SHP-SYN-1",
        "origin_country": "IN",
        "destination_country": "AE",
        "archived_at": None,
    }
    return SimpleNamespace(**{**base, **kw})


def _line(shipment_id: uuid.UUID, no: int, **kw: Any) -> Any:
    base = {
        "id": uuid.uuid4(),
        "shipment_id": shipment_id,
        "line_no": no,
        "description": f"Synthetic goods {no}",
        "hs_code": "6302.60",
        "origin_country": None,
        "product_id": None,
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def w() -> World:
    s = _shipment()
    other = _shipment(ref="SHP-SYN-2")
    product = uuid.uuid4()
    first = _line(s.id, 1, origin_country="IN")
    second = _line(s.id, 2, product_id=product)
    bare = _line(s.id, 3)
    foreign = _line(other.id, 1, origin_country="IN")
    chamber = SimpleNamespace(
        id=uuid.uuid4(),
        legal_name="Synthetic Chamber",
        roles=["certifying_body"],
        archived_at=None,
    )
    buyer = SimpleNamespace(
        id=uuid.uuid4(), legal_name="Synthetic Buyer", roles=["customer"], archived_at=None
    )
    gone = SimpleNamespace(
        id=uuid.uuid4(), legal_name="Old Chamber", roles=["certifying_body"], archived_at=NOW
    )
    doc = SimpleNamespace(
        id=uuid.uuid4(), document_type_code="COO_CERT", shipment_id=s.id, archived_at=None
    )
    return World(
        shipment=s,
        other_shipment=other,
        lines={x.id: x for x in (first, second, bare, foreign)},
        parties={p.id: p for p in (chamber, buyer, gone)},
        documents={doc.id: doc},
        product_origins={product: "BD"},
    )


def _service(w: World, forms: Sequence[OriginFormSpec] = ()) -> OriginCertificateService:
    repos = OriginCertificateRepositories(
        certificates=cast(Any, FakeCertificates(w)),
        lines=cast(Any, FakeLines(w)),
        lookups=cast(Any, FakeLookups(w)),
        audit=cast(Any, FakeAudit(w)),
        events=cast(Any, FakeEvents(w)),
    )
    ctx = TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    return OriginCertificateService(
        ctx,
        repos,
        shipment_facts=FakeFacts(w),
        forms_for=lambda exporting, importing: tuple(forms) if importing == "AE" else (),
    )


def _ids(w: World) -> list[uuid.UUID]:
    """The shipment's two lines with an origin (line 1 its own, line 2 its product's)."""
    return [x.id for x in w.lines.values() if x.shipment_id == w.shipment.id][:2]


def _chamber(w: World) -> uuid.UUID:
    return next(p.id for p in w.parties.values() if p.legal_name == "Synthetic Chamber")


def _create(w: World, **kw: Any) -> OriginCertificateCreate:
    data: dict[str, Any] = {
        "kind": "non_preferential",
        "form_code": "chamber_coo",
        "form_name": "Certificate of Origin (chamber of commerce)",
        "issuing_body_party_id": _chamber(w),
        "lines": [{"shipment_line_id": i} for i in _ids(w)],
    }
    data.update(kw)
    return OriginCertificateCreate.model_validate(data)


def _pref(w: World, **kw: Any) -> OriginCertificateCreate:
    data: dict[str, Any] = {
        "kind": "preferential",
        "agreement_code": "SYN-FTA",
        "form_code": "SYN-PREF",
        "form_name": "Synthetic preferential",
        "lines": [{"shipment_line_id": i, "origin_criterion": "WO"} for i in _ids(w)],
    }
    data.update(kw)
    return _create(w, **data)


async def _code(coro: Any) -> str:
    with pytest.raises((UnprocessableError, ConflictError)) as info:
        await coro
    details = info.value.details or {}
    return str(details["code"])


# ---------------------------------------------------------------- AC1


async def test_ac1_create_defaults(w: World) -> None:
    service = _service(w)
    cert = await service.create(w.shipment.id, _create(w))
    assert cert.status is OriginCertificateStatus.DRAFT
    assert cert.version == 1
    assert (cert.exporting_country, cert.importing_country) == ("IN", "AE")
    assert cert.issuing_body_name == "Synthetic Chamber"
    assert [(x.line_no, x.description, x.hs_code) for x in cert.lines] == [
        (1, "Synthetic goods 1", "6302.60"),
        (2, "Synthetic goods 2", "6302.60"),
    ]
    # Line 1 from the line, line 2 from its product.
    assert [x.origin_country for x in cert.lines] == ["IN", "BD"]
    assert w.events[-1]["type"] == "origin_certificate.created"
    assert w.events[-1]["subject_id"] == w.shipment.id
    assert w.events[-1]["payload"]["certificate_id"] == str(cert.id)
    assert w.audits[-1]["action"] == "create"
    assert "lines" in w.audits[-1]["changes"]


async def test_ac1_a_stated_origin_wins_over_line_and_product(w: World) -> None:
    ids = _ids(w)
    cert = await _service(w).create(
        w.shipment.id,
        _create(w, lines=[{"shipment_line_id": ids[1], "origin_country": "vn"}]),
    )
    assert cert.lines[0].origin_country == "VN"


async def test_ac1_exporting_country_is_needed(w: World) -> None:
    w.shipment.origin_country = None
    data = _create(w)
    assert await _code(_service(w).create(w.shipment.id, data)) == "exporting_country_required"
    ok = await _service(w).create(w.shipment.id, _create(w, exporting_country="IN"))
    assert ok.exporting_country == "IN"


# ---------------------------------------------------------------- AC2


async def test_ac2_validation(w: World) -> None:
    service = _service(w)
    sid = w.shipment.id
    ids = _ids(w)
    foreign = next(x.id for x in w.lines.values() if x.shipment_id == w.other_shipment.id)
    bare = next(x.id for x in w.lines.values() if x.line_no == 3 and x.shipment_id == sid)
    buyer = next(p.id for p in w.parties.values() if p.legal_name == "Synthetic Buyer")
    archived = next(p.id for p in w.parties.values() if p.archived_at is not None)
    cases = [
        (_pref(w, agreement_code=None), "agreement_required"),
        (_create(w, agreement_code="SYN-FTA"), "agreement_on_non_preferential"),
        (
            _create(w, lines=[{"shipment_line_id": ids[0], "origin_criterion": "WO"}]),
            "criterion_on_non_preferential",
        ),
        (_create(w, lines=[{"shipment_line_id": foreign}]), "certificate_line_foreign"),
        (_create(w, lines=[{"shipment_line_id": uuid.uuid4()}]), "certificate_line_foreign"),
        (_create(w, issuing_body_party_id=buyer), "issuing_body_invalid"),
        (_create(w, issuing_body_party_id=archived), "issuing_body_invalid"),
        (_create(w, issuing_body_party_id=uuid.uuid4()), "issuing_body_invalid"),
        (_create(w, lines=[{"shipment_line_id": bare}]), "origin_country_required"),
    ]
    for data, code in cases:
        assert await _code(service.create(sid, data)) == code
    assert w.certs == {}
    assert w.events == []
    # An issuing body is optional (not chosen yet).
    cert = await service.create(sid, _create(w, issuing_body_party_id=None))
    assert cert.issuing_body_name is None


@pytest.mark.parametrize(
    "body",
    [
        {"form_name": ""},
        {"form_code": "x" * 31},
        {"lines": []},
        {"lines": "duplicate"},
        {"exporting_country": "IND"},
        {"kind": "both"},
        {"unexpected": 1},
    ],
)
def test_ac2_schema_refuses_bad_input(w: World, body: dict[str, Any]) -> None:
    data: dict[str, Any] = {
        "kind": "non_preferential",
        "form_code": "c",
        "form_name": "n",
        "lines": [{"shipment_line_id": str(uuid.uuid4())}],
    }
    if body.get("lines") == "duplicate":
        same = str(uuid.uuid4())
        body = {"lines": [{"shipment_line_id": same}, {"shipment_line_id": same}]}
    with pytest.raises(ValidationError):
        OriginCertificateCreate.model_validate({**data, **body})


async def test_unknown_or_archived_shipment_is_404(w: World) -> None:
    with pytest.raises(NotFoundError):
        await _service(w).create(uuid.uuid4(), _create(w))
    with pytest.raises(NotFoundError):
        await _service(w).list(uuid.uuid4())
    w.shipment.archived_at = NOW
    with pytest.raises(NotFoundError):
        await _service(w).create(w.shipment.id, _create(w))
    assert await _service(w).list(w.shipment.id) == []  # reads still work


# ---------------------------------------------------------------- AC3


def test_ac3_the_transition_table() -> None:
    st = OriginCertificateStatus
    assert ORIGIN_TRANSITIONS[st.DRAFT] == {st.APPLIED, st.CANCELLED}
    assert ORIGIN_TRANSITIONS[st.APPLIED] == {st.ISSUED, st.REJECTED, st.CANCELLED}
    assert ORIGIN_TRANSITIONS[st.REJECTED] == {st.CANCELLED}
    assert ORIGIN_TRANSITIONS[st.ISSUED] == frozenset()
    assert ORIGIN_TRANSITIONS[st.CANCELLED] == frozenset()


async def test_ac3_transitions_and_lock(w: World) -> None:
    service = _service(w)
    sid = w.shipment.id
    cert = await service.create(sid, _pref(w))
    doc = next(iter(w.documents))

    issue = ToIssued(to="issued", certificate_no="SYN-1", issued_on=date(2026, 12, 3))
    assert await _code(service.transition(sid, cert.id, issue, expected_version=1)) == (
        "certificate_transition_invalid"
    )
    applied = await service.transition(
        sid,
        cert.id,
        ToApplied(to="applied", applied_on=date(2026, 12, 1), application_ref="APP-1"),
        expected_version=1,
    )
    assert (applied.status, applied.applied_on, applied.application_ref) == (
        OriginCertificateStatus.APPLIED,
        date(2026, 12, 1),
        "APP-1",
    )
    assert applied.version == 2
    assert w.events[-1]["type"] == "origin_certificate.applied"
    assert w.events[-1]["payload"]["from"] == "draft"
    assert w.facts_changed == []

    # Draft-only fields.
    edit = OriginCertificateUpdate(form_name="Changed")
    assert await _code(service.update(sid, cert.id, edit, expected_version=2)) == (
        "certificate_not_draft"
    )
    # Stale version on a valid move: 412.
    with pytest.raises(PreconditionFailedError):
        await service.transition(sid, cert.id, issue, expected_version=1)
    early = ToIssued(to="issued", certificate_no="SYN-1", issued_on=date(2026, 11, 30))
    assert await _code(service.transition(sid, cert.id, early, expected_version=2)) == (
        "issued_before_applied"
    )
    bad_doc = ToIssued(
        to="issued", certificate_no="SYN-1", issued_on=date(2026, 12, 3), issued_document_id=sid
    )
    assert await _code(service.transition(sid, cert.id, bad_doc, expected_version=2)) == (
        "issued_document_invalid"
    )
    # An issued certificate filed on no shipment isn't this shipment's either.
    loose = SimpleNamespace(
        id=uuid.uuid4(), document_type_code="COO_CERT", shipment_id=None, archived_at=None
    )
    w.documents[loose.id] = loose
    loose_doc = ToIssued(
        to="issued",
        certificate_no="SYN-1",
        issued_on=date(2026, 12, 3),
        issued_document_id=loose.id,
    )
    assert await _code(service.transition(sid, cert.id, loose_doc, expected_version=2)) == (
        "issued_document_invalid"
    )
    issued = await service.transition(
        sid,
        cert.id,
        ToIssued(
            to="issued",
            certificate_no="SYN-1",
            issued_on=date(2026, 12, 3),
            issued_document_id=doc,
        ),
        expected_version=2,
    )
    assert (issued.status, issued.certificate_no, issued.issued_document_id) == (
        OriginCertificateStatus.ISSUED,
        "SYN-1",
        doc,
    )
    assert w.facts_changed == [sid]  # the shipment's tracks are re-derived
    assert w.audits[-1]["changes"]["status"] == {"from": "applied", "to": "issued"}

    # Locked, even with a stale ETag.
    for version in (3, 1):
        for edit in (
            OriginCertificateUpdate(form_code="OTHER"),
            OriginCertificateUpdate(lines=[{"shipment_line_id": _ids(w)[0]}]),  # type: ignore[list-item]
        ):
            assert await _code(service.update(sid, cert.id, edit, expected_version=version)) == (
                "certificate_issued_locked"
            )
    cancel = OriginCertificateToCancelled(to="cancelled", reason="x")
    assert await _code(service.transition(sid, cert.id, cancel, expected_version=3)) == (
        "certificate_transition_invalid"
    )
    ws_ref = await service.update(
        sid, cert.id, OriginCertificateUpdate(worksheet_ref="WS-1"), expected_version=3
    )
    assert (ws_ref.worksheet_ref, ws_ref.version) == ("WS-1", 4)


async def test_ac3_reject_then_cancel(w: World) -> None:
    service = _service(w)
    sid = w.shipment.id
    cert = await service.create(sid, _create(w))
    await service.transition(
        sid, cert.id, ToApplied(to="applied", applied_on=date(2026, 12, 1)), expected_version=1
    )
    rejected = await service.transition(
        sid, cert.id, ToRejected(to="rejected", reason="Missing invoice"), expected_version=2
    )
    assert (rejected.status, rejected.reason) == (
        OriginCertificateStatus.REJECTED,
        "Missing invoice",
    )
    again = ToApplied(to="applied", applied_on=date(2026, 12, 2))
    assert await _code(service.transition(sid, cert.id, again, expected_version=3)) == (
        "certificate_transition_invalid"
    )
    cancelled = await service.transition(
        sid,
        cert.id,
        OriginCertificateToCancelled(to="cancelled", reason="New application"),
        expected_version=3,
    )
    assert cancelled.status is OriginCertificateStatus.CANCELLED
    edit = OriginCertificateUpdate(worksheet_ref="WS")
    assert await _code(service.update(sid, cert.id, edit, expected_version=4)) == (
        "certificate_cancelled"
    )
    for bad in ({"to": "rejected"}, {"to": "cancelled", "reason": ""}):
        with pytest.raises(ValidationError):
            (
                ToRejected if bad["to"] == "rejected" else OriginCertificateToCancelled
            ).model_validate(bad)


async def test_ac3_draft_edits_revalidate(w: World) -> None:
    service = _service(w)
    sid = w.shipment.id
    cert = await service.create(sid, _create(w))
    ids = _ids(w)
    edited = await service.update(
        sid,
        cert.id,
        OriginCertificateUpdate.model_validate(
            {
                "kind": "preferential",
                "agreement_code": "SYN-FTA",
                "lines": [{"shipment_line_id": ids[1], "origin_criterion": "PSR"}],
            }
        ),
        expected_version=1,
    )
    assert edited.version == 2
    assert [(x.line_no, x.origin_criterion) for x in edited.lines] == [(2, "PSR")]
    assert w.events[-1]["type"] == "origin_certificate.updated"
    assert "lines" in w.events[-1]["payload"]["fields"]
    back = OriginCertificateUpdate.model_validate(
        {"kind": "non_preferential", "agreement_code": None}
    )
    assert await _code(service.update(sid, cert.id, back, expected_version=2)) == (
        "criterion_on_non_preferential"
    )
    clear = OriginCertificateUpdate.model_validate({"form_name": None})
    assert await _code(service.update(sid, cert.id, clear, expected_version=2)) == "field_required"
    with pytest.raises(PreconditionFailedError):
        await service.update(
            sid, cert.id, OriginCertificateUpdate(worksheet_ref="a"), expected_version=1
        )
    same = await service.update(
        sid, cert.id, OriginCertificateUpdate(form_code=edited.form_code), expected_version=2
    )
    assert same.version == 2
    with pytest.raises(NotFoundError):
        await service.update(
            w.other_shipment.id, cert.id, OriginCertificateUpdate(), expected_version=2
        )


# ---------------------------------------------------------------- AC4


def test_ac4_requirement_codes() -> None:
    assert satisfied_codes("non_preferential") == ("COO",)
    assert set(satisfied_codes("preferential")) >= {"COO", "COO_PREF"}


async def test_ac4_requirement_satisfied(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The requirements hook turns issued certificates into approved COO facts."""
    from app.services.shipments import requirements

    issued = SimpleNamespace(issued_document_id=uuid.uuid4(), kind="preferential", updated_at=NOW)

    class FakeRepo:
        def __init__(self, db: Any) -> None:
            self.db = db

        async def issued_for_shipment(self, shipment_id: uuid.UUID) -> list[Any]:
            return [issued]

    import app.repositories.origin_certificate as repo_module

    monkeypatch.setattr(repo_module, "OriginCertificateRepository", FakeRepo)
    repos = cast(Any, SimpleNamespace(requirements=SimpleNamespace(db=object())))
    facts = await requirements.origin_certified(repos, uuid.uuid4())
    by_code = {f.document_type_code: f for f in facts}
    assert {"COO", "COO_PREF"} <= set(by_code)
    for fact in by_code.values():
        assert fact.status == "approved"
        assert fact.id == issued.issued_document_id
    status, current = requirements.document_status("COO", facts)
    assert (status.value, current) == ("approved", issued.issued_document_id)


# ---------------------------------------------------------------- AC5

SYN_FORMS = (
    OriginFormSpec(
        code="SYN-NP",
        name="Synthetic non-preferential form",
        kind=OriginKind.NON_PREFERENTIAL,
        agreement_code=None,
        issuing_body_kind="chamber of commerce",
        verified=False,
    ),
    OriginFormSpec(
        code="SYN-PREF",
        name="Synthetic preferential form",
        kind=OriginKind.PREFERENTIAL,
        agreement_code="SYN-FTA",
        issuing_body_kind="customs authority",
        verified=True,
    ),
)


async def test_ac5_forms_from_pack(w: World) -> None:
    service = _service(w, SYN_FORMS)
    listed = await service.forms(w.shipment.id)
    assert {f.code for f in listed} >= {"SYN-NP", "SYN-PREF"}
    assert await service.forms(w.shipment.id, importing_country="DE") == []
    sid = w.shipment.id
    assert await _code(service.create(sid, _create(w))) == "form_unknown"
    assert await _code(service.create(sid, _create(w, form_code="SYN-PREF"))) == "form_unknown"
    assert await _code(service.create(sid, _pref(w, agreement_code="OTHER-FTA"))) == (
        "form_unknown"
    )
    # A listed form is stored as the pack lists it, whatever code case and name were typed.
    typed = await service.create(sid, _create(w, form_code="syn-np", form_name="my own words"))
    assert (typed.form_code, typed.form_name) == ("SYN-NP", "Synthetic non-preferential form")
    pref = await service.create(sid, _pref(w, form_code="syn-pref"))
    assert (pref.form_code, pref.form_name, pref.agreement_code) == (
        "SYN-PREF",
        "Synthetic preferential form",
        "SYN-FTA",
    )
    edited = await service.update(
        sid,
        typed.id,
        OriginCertificateUpdate(form_name="Renamed by hand"),
        expected_version=typed.version,
    )
    assert edited.form_name == "Synthetic non-preferential form"
    assert edited.version == typed.version  # nothing actually changed
    # No forms listed for this destination: anything named is accepted.
    free = await service.create(sid, _create(w, importing_country="DE"))
    assert free.importing_country == "DE"
    # `_global` lists none.
    assert await _service(w).forms(w.shipment.id) == []


def test_ac5_global_default_and_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    assert provider_for(GLOBAL_PACK)("AE") == ()
    assert no_origin_forms("AE") == ()
    assert origin_forms(None, "AE") == ()
    assert origin_forms("IN", "XXX") == ()
    # A pack that registers no provider gets `_global`'s empty default. Pinned to `_global` alone:
    # country packs register their real forms as E07 lands them.
    monkeypatch.setattr(origin, "_PROVIDERS", {GLOBAL_PACK: origin._PROVIDERS[GLOBAL_PACK]})
    assert origin_forms("IN", "AE") == ()

    def provider(destination_iso2: str) -> tuple[OriginFormSpec, ...]:
        return SYN_FORMS if destination_iso2 == "AE" else ()

    register_origin_forms("ZZ-TEST", provider)
    register_origin_forms("ZZ-TEST", provider)  # the same provider again is harmless
    with pytest.raises(ValueError, match="already registered"):
        register_origin_forms("ZZ-TEST", no_origin_forms)
    assert provider_for("ZZ-TEST")("AE") == SYN_FORMS
    assert provider_for("UNKNOWN") is origin._PROVIDERS[GLOBAL_PACK]
    from app.packs.registry import get_pack

    monkeypatch.setitem(origin._PROVIDERS, get_pack("IN").code, provider)
    assert origin_forms("in", "ae") == SYN_FORMS


def test_ac5_find_form_matches_code_kind_and_agreement() -> None:
    assert find_form(SYN_FORMS, " syn-np ", OriginKind.NON_PREFERENTIAL, None) is SYN_FORMS[0]
    assert find_form(SYN_FORMS, "SYN-NP", OriginKind.PREFERENTIAL, "SYN-FTA") is None
    assert find_form(SYN_FORMS, "SYN-PREF", OriginKind.PREFERENTIAL, "SYN-FTA") is SYN_FORMS[1]
    assert find_form(SYN_FORMS, "SYN-PREF", OriginKind.PREFERENTIAL, "OTHER") is None


@pytest.mark.parametrize(
    "kw",
    [
        {"code": ""},
        {"code": "x" * 31},
        {"name": " "},
        {"issuing_body_kind": ""},
        {"kind": OriginKind.PREFERENTIAL, "agreement_code": None},
        {"agreement_code": "SYN-FTA"},
    ],
)
def test_ac5_a_pack_form_validates_itself(kw: dict[str, Any]) -> None:
    base: dict[str, Any] = {
        "code": "SYN",
        "name": "Synthetic",
        "kind": OriginKind.NON_PREFERENTIAL,
        "agreement_code": None,
        "issuing_body_kind": "chamber",
        "verified": False,
    }
    with pytest.raises(ValueError, match="origin form"):
        OriginFormSpec(**{**base, **kw})


# ---------------------------------------------------------------- AC6

# The COO built-in before #317, byte for byte: the data sheet of a shipment without a certificate
# must render exactly as it did.
COO_BEFORE = """{% extends "_base.html" %}
{% import "_macros.html" as m %}
{% block heading %}{{ t.coo.heading }}{% endblock %}
{% block body %}
<p>{{ t.coo.intro }}</p>
<table class="meta">
  <tr><th>{{ t.common.reference }}</th><td>{{ m.f("doc.number", doc.number) }}</td><th>{{ t.common.date }}</th><td>{{ m.f("doc.date", doc.date) }}</td></tr>
  {% if refs.pi_number %}<tr><th>{{ t.refs.invoice_reference }}</th><td>{{ refs.pi_number }}</td><th></th><td></td></tr>{% endif %}
</table>
<div class="parties">
  <div class="party"><h3>{{ t.coo.exporter }}</h3>{{ m.block("shipper.text", seller.block) }}</div>
  <div class="party"><h3>{{ t.coo.consignee }}</h3>{{ m.block("consignee.text", consignee.lines) }}</div>
</div>
<table class="meta">
  <tr><th>{{ t.coo.origin }}</th><td>{{ transport.origin_country }}</td></tr>
  <tr><th>{{ t.coo.destination }}</th><td>{{ transport.destination_country }}</td></tr>
  <tr><th>{{ t.coo.transport }}</th><td>{{ transport.mode }} {{ transport.vessel }} {{ transport.voyage }}{% if transport.pol %} {{ t.coo.from_port }} {{ m.f("transport.pol", transport.pol) }}{% endif %}{% if transport.pod %} {{ t.coo.to_port }} {{ m.f("transport.pod", transport.pod) }}{% endif %}</td></tr>
</table>
<table class="grid">
  <tr><th>{{ t.goods.marks }}</th><th>{{ t.goods.description_of_goods }}</th><th>{{ t.goods.hs_code }}</th><th>{{ t.goods.origin }}</th><th class="num">{{ t.goods.quantity }}</th><th>{{ t.goods.unit }}</th><th class="num">{{ t.goods.gross }}</th><th>{{ t.goods.unit }}</th></tr>
  {% for l in lines %}{% set i = loop.index0 %}
  <tr><td>{{ l.marks }}</td><td>{{ l.description }}</td><td>{% if l.hs_code %}{{ m.f("lines." ~ i ~ ".hs_code", l.hs_code) }}{% endif %}</td><td>{{ l.origin }}</td><td class="num">{{ l.quantity }}</td><td>{{ l.unit }}</td><td class="num">{{ l.gross_weight }}</td><td>{{ l.weight_unit }}</td></tr>
  {% endfor %}
</table>
<table class="totals grid">
  {% if totals.gross_weight_kg %}<tr><th>{{ t.totals.gross_weight_kg }}</th><td class="num">{{ m.f("totals.gross_weight_kg", totals.gross_weight_kg) }}</td></tr>{% endif %}
</table>
{% endblock %}
"""


def _snap(kind: str = "preferential") -> OriginCertificateSnap:
    return OriginCertificateSnap(
        kind="preferential" if kind == "preferential" else "non_preferential",
        form_code="SYN-PREF",
        form_name="Synthetic preferential certificate",
        agreement_code="SYN-FTA" if kind == "preferential" else None,
        issuing_body="Synthetic Chamber",
        exporting_country="IN",
        importing_country="AE",
        status="issued",
        applied_on=date(2026, 12, 1),
        application_ref="APP-SYN-1",
        certificate_no="SYN-CERT-9",
        issued_on=date(2026, 12, 3),
        lines=[
            OriginCertificateLineSnap(
                line_no=1,
                description="Synthetic towels",
                hs_code="6302.60",
                origin_country="IN",
                origin_criterion="WO" if kind == "preferential" else None,
            )
        ],
    )


def test_ac6_coo_prints() -> None:
    ctx = sample_context(ComposeDocType.COO)
    with_cert = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"origin_certificate": _snap()})}
    )
    html = render(builtin(ComposeDocType.COO).source, build_view(with_cert))
    for needle in (
        "6. Certificate applied for",
        "<th>Kind</th><td>Preferential</td>",
        "<th>Status</th><td>Issued</td>",
        "Synthetic preferential certificate (SYN-PREF)",
        "<th>Trade agreement</th><td>SYN-FTA</td>",
        "<th>Issuing body</th><td>Synthetic Chamber</td>",
        "<th>Application reference</th><td>APP-SYN-1</td>",
        "<th>Applied on</th><td>2026-12-01</td>",
        "<th>Certificate no.</th><td>SYN-CERT-9</td>",
        "<th>Issued on</th><td>2026-12-03</td>",
        "<th>Origin criterion</th>",
        "<td>1</td><td>Synthetic towels</td><td>6302.60</td><td>IN</td><td>WO</td>",
    ):
        assert needle in html, needle

    plain = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"origin_certificate": _snap("np")})}
    )
    np_html = render(builtin(ComposeDocType.COO).source, build_view(plain))
    assert "<th>Kind</th><td>Non-preferential</td>" in np_html
    assert "Origin criterion" not in np_html


def test_ac6_a_sheet_without_a_certificate_is_unchanged() -> None:
    ctx = sample_context(ComposeDocType.COO)
    assert ctx.master.origin_certificate is None
    view = build_view(ctx)
    assert view["origin_certificate"] is None
    now = render(builtin(ComposeDocType.COO).source, view)
    before = render(COO_BEFORE, view)
    assert now == before
    assert "Certificate applied for" not in now


def test_ac6_other_documents_ignore_the_certificate() -> None:
    ctx = sample_context(ComposeDocType.CI)
    with_cert = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"origin_certificate": _snap()})}
    )
    html = render(builtin(ComposeDocType.CI).source, build_view(with_cert))
    assert html == render(builtin(ComposeDocType.CI).source, build_view(ctx))
