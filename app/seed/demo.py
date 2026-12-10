"""`uv run python -m app.seed demo`: the synthetic Meridian Exports workspace (BUILD_PROMPT §15,
ADR 0064), plus a smaller EU importer workspace that proves the other trade direction and tenant
isolation.

How it works: the seed drives the real API in-process (ASGI) as the demo users, so every record goes
through the same services, numbering, audit trail, coordinator and approvals as in production.
What has no API (inbound email, tracking events from the carrier, document reading, learned memory)
runs through the real workflows with scripted fake models (`app.seed.demo_ai`) and the fake
tracking provider. Everything is synthetic.

Idempotent: a finished workspace carries a `demo.seeded` event and is left alone; an interrupted
run resumes, skipping what exists (parties by name, products by SKU, orders and shipments by their
reference, emails by provider message id). Development and test only.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI

from app.ai.readers.documents import NameEquivalenceReader
from app.api.deps import (
    get_ai_router,
    get_auth,
    get_check_workflow_service,
    get_memory_index,
    get_model_router,
    get_object_storage,
    get_product_index,
    get_queue,
    get_session_factory,
    get_tracking_provider_registry,
    get_upload_scanner,
)
from app.clients.auth.fake import FakeAuthProvider
from app.clients.embeddings.base import EmbeddingProvider
from app.clients.embeddings.factory import build_embeddings
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.base import ObjectStorage
from app.clients.storage.factory import get_storage
from app.clients.tracking.factory import TrackingProviders
from app.clients.tracking.fake import FakeTrackingProvider
from app.clients.vectors.factory import get_vector_store
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType, TradeRole
from app.core.exceptions import AppError, ConfigError
from app.core.logging import get_logger
from app.core.numbering import DEFAULT_SERIES, period_label
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.db.vectors import VectorRepository
from app.main import create_app
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.extraction import workflow_scope
from app.repositories.numbering import NumberingRepository
from app.schemas.activity import NumberingSeriesWrite
from app.schemas.auth import TenantProvision
from app.seed.demo_ai import DemoAI
from app.seed.demo_data import (
    CARRIER_PREFIX,
    DEMO_ORG,
    DEMO_SLUG,
    FIRST_SHIPMENT,
    INVOICE_FIRST,
    LANES,
    PARTIES,
    PI_SEQ,
    PRODUCTS,
    QUOTATION_SEQ,
    RFQ_FIRST,
    RFQS,
    SHIPMENTS,
    USERS,
    DemoShipment,
    Lane,
)
from app.services.approval_service import ApprovalSettings
from app.services.check_workflow_service import CheckWorkflowService
from app.services.memory_index import MemoryIndex
from app.services.numbering_service import NumberingService
from app.services.product_index_service import ProductIndexService
from app.services.provisioning_service import ProvisioningService

log = get_logger("seed.demo")

API = "/api/v1"
SEEDED_EVENT = "demo.seeded"
# How far `_advance` drives a demo shipment (`DemoShipment.progress`), in order.
PROGRESS = ("planning", "booking", "docs", "customs", "at_sea", "arrived", "payment", "closed")
WAIVE_REASON = "Synthetic demo: handled outside EximFlow"


class DemoSeedError(RuntimeError):
    """A demo step failed (the API refused something); the message says which and why."""


@dataclass
class DemoReport:
    tenant_id: uuid.UUID
    slug: str
    already_seeded: bool
    counts: dict[str, int] = field(default_factory=dict)
    # --- #237 seed modules: records each module created here (-1: it was already seeded)
    modules: dict[str, int] = field(default_factory=dict)

    def bump(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n


def _iso(at: datetime) -> str:
    return at.isoformat()


def _at(day: date, hour: int = 9) -> datetime:
    return datetime.combine(day, time(hour, 0), tzinfo=UTC)


@dataclass(frozen=True)
class DemoResponse:
    """One API response as `DemoClient.call_full` returns it: status, headers and parsed body."""

    status: int
    headers: httpx.Headers
    body: Any


@dataclass
class DemoClient:
    """The real API in-process, as the synthetic users of one workspace."""

    http: httpx.AsyncClient
    org: str
    # Auth subjects are `<prefix><user key>` (one identity per person across workspaces).
    prefix: str = "demo_"

    def headers(self, user: str = "owner") -> dict[str, str]:
        return {"Authorization": f"Bearer fake:{self.org}:{self.prefix}{user}"}

    async def call_full(
        self,
        method: str,
        url: str,
        body: Mapping[str, Any] | None = None,
        *,
        user: str = "owner",
        expect: tuple[int, ...] = (200, 201),
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        files: Any = None,
        data: Mapping[str, str] | None = None,
    ) -> DemoResponse:
        r = await self.http.request(
            method,
            url if url.startswith("/") else f"{API}/{url}",
            json=dict(body) if body is not None else None,
            params=dict(params) if params else None,
            headers={**self.headers(user), **(headers or {})},
            files=files,
            data=dict(data) if data else None,
        )
        if r.status_code not in expect:
            raise DemoSeedError(f"{method} {url}: {r.status_code} {r.text[:600]}")
        return DemoResponse(r.status_code, r.headers, r.json() if r.content else None)

    async def call(
        self,
        method: str,
        url: str,
        body: Mapping[str, Any] | None = None,
        *,
        user: str = "owner",
        expect: tuple[int, ...] = (200, 201),
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        files: Any = None,
        data: Mapping[str, str] | None = None,
    ) -> Any:
        return (
            await self.call_full(
                method,
                url,
                body,
                user=user,
                expect=expect,
                params=params,
                headers=headers,
                files=files,
                data=data,
            )
        ).body

    async def get(self, url: str, *, user: str = "owner", **params: Any) -> Any:
        return await self.call("GET", url, user=user, params=params or None)

    async def post(
        self, url: str, body: Mapping[str, Any] | None = None, *, user: str = "owner", **kw: Any
    ) -> Any:
        return await self.call("POST", url, body if body is not None else {}, user=user, **kw)

    async def patch(
        self, url: str, body: Mapping[str, Any], version: int | None, *, user: str = "owner"
    ) -> Any:
        headers = {"If-Match": f'W/"{version}"'} if version is not None else {}
        return await self.call("PATCH", url, body, user=user, headers=headers)


class DemoWorld:
    """The runtime pieces the seed (and the walkthrough) share: scripted AI, fake queue, fake
    tracking provider, storage, and an ASGI app wired to them."""

    def __init__(self, sessions: SessionMaker, *, storage: ObjectStorage | None = None) -> None:
        settings = get_settings()
        if not settings.allows_fakes:
            raise ConfigError("The demo seed runs only in development or test (APP_ENV).")
        self.sessions = sessions
        self.storage = storage or get_storage()
        self.ai = DemoAI()
        self.queue = FakeTaskQueue()
        self.tracking = FakeTrackingProvider()
        self.providers = TrackingProviders({"fake": self.tracking}, "fake")
        self.router = self.ai.router(sessions)
        self.embeddings = self._embeddings()
        self.app = self._app()

    @staticmethod
    def _embeddings() -> EmbeddingProvider:
        settings = get_settings()
        try:
            return build_embeddings(settings)
        except ConfigError:  # no embedding key locally: deterministic fake vectors
            return FakeEmbeddings(dimensions=settings.embedding_dimensions)

    def product_index(self) -> ProductIndexService:
        return ProductIndexService(VectorRepository(get_vector_store()), self.embeddings)

    def check_workflow(self) -> CheckWorkflowService:
        return CheckWorkflowService(
            workflow_scope(self.sessions),
            NameEquivalenceReader(self.router),
            approvals=ApprovalSettings.from_config(),
        )

    def _app(self) -> FastAPI:
        app = create_app()
        o = app.dependency_overrides
        o[get_session_factory] = lambda: self.sessions
        o[get_auth] = FakeAuthProvider
        o[get_object_storage] = lambda: self.storage
        o[get_upload_scanner] = FakeScanner
        o[get_queue] = lambda: self.queue
        o[get_model_router] = lambda: self.router
        o[get_ai_router] = lambda: self.router
        o[get_tracking_provider_registry] = lambda: self.providers
        o[get_check_workflow_service] = self.check_workflow
        o[get_product_index] = self.product_index
        o[get_memory_index] = lambda: MemoryIndex(
            VectorRepository(get_vector_store()), self.embeddings
        )
        return app

    def client(self, org: str, prefix: str = "demo_") -> DemoClient:
        transport = httpx.ASGITransport(app=self.app)
        return DemoClient(
            httpx.AsyncClient(transport=transport, base_url="http://demo"), org, prefix
        )


# ====================================================================== the seeder


class MeridianSeeder:
    """Meridian Exports, Mumbai / Mundra (India pack, fiscal year from April)."""

    def __init__(self, world: DemoWorld, *, now: datetime | None = None) -> None:
        self.w = world
        self.now = (now or clock.now()).replace(microsecond=0)
        self.today = self.now.date()
        self.rng = random.Random(409)  # noqa: S311 - synthetic data, not security
        self.parties: dict[str, str] = {}
        self.contacts: dict[str, list[dict[str, Any]]] = {}
        self.products: dict[str, str] = {}
        self.orders: dict[int, dict[str, Any]] = {}
        self.shipments: dict[int, dict[str, Any]] = {}
        self.invoices: dict[int, dict[str, Any]] = {}
        self.tenant_id: uuid.UUID | None = None
        self.c: DemoClient | None = None
        self.report: DemoReport | None = None

    @property
    def api(self) -> DemoClient:
        assert self.c is not None
        return self.c

    @property
    def ctx(self) -> TenantContext:
        assert self.tenant_id is not None
        return TenantContext(tenant_id=self.tenant_id, actor_type=ActorType.SYSTEM)

    @property
    def ai_ctx(self) -> TenantContext:
        assert self.tenant_id is not None
        return TenantContext(tenant_id=self.tenant_id, actor_type=ActorType.AI)

    # ---------------------------------------------------------------- entry

    async def run(self) -> DemoReport:
        tenant_id = await self._provision()
        self.tenant_id = tenant_id
        report = DemoReport(tenant_id, DEMO_SLUG, already_seeded=await self._seeded())
        self.report = report
        if report.already_seeded:
            log.info("demo_already_seeded", tenant_id=str(tenant_id))
            return report
        self.c = self.w.client(DEMO_ORG)
        try:
            await self._users()
            await self.api.patch("workspace", {"timezone": "Asia/Kolkata"}, None)
            await self.api.post("rule-packs/install-starter", expect=(200,))
            await self._parties()
            await self._products()
            await self._numbering_defaults()
            await self._orders()
            await self._shipments()
            await self._lut()
            await self._invoices_and_payments()

            from app.seed.demo_flows import DemoFlows

            flows = DemoFlows(self)
            await flows.run()
            await self._margin_floor()
            await self._mark_seeded()
        finally:
            await self.api.http.aclose()
        return report

    async def _provision(self) -> uuid.UUID:
        owner = USERS[0]
        tenant_id, _ = await ProvisioningService(self.w.sessions).provision(
            TenantProvision(
                name="Meridian Exports",
                slug=DEMO_SLUG,
                country="IN",
                base_currency="INR",
                timezone="Asia/Kolkata",
                trade_roles=[TradeRole.EXPORTER],
                external_org_id=DEMO_ORG,
                owner_email=owner.email,
                owner_name=owner.name,
                owner_auth_provider="fake",
                owner_auth_subject=owner.subject,
            ),
            fiscal_year_start_month=4,
        )
        return tenant_id

    async def _seeded(self) -> bool:
        async with tenant_session(self.ctx, self.w.sessions) as s:
            return await EventRepository(s).exists_of_type(SEEDED_EVENT)

    async def _margin_floor(self) -> None:
        """A 10% quotation margin floor, written last so no seeded quotation is blocked by it
        (QUO-07): below-cost quotes then really need a margin approval. The PUT replaces the whole
        object, so the other limits are passed back as read."""
        current = await self.api.get("settings/approval-limits")
        await self.api.call(
            "PUT",
            "settings/approval-limits",
            {
                "margin_floor_pct": "10",
                "role_limits": current["role_limits"],
                "payment_threshold": current["payment_threshold"],
            },
            headers={"If-Match": f'W/"{current["version"]}"'},
        )

    async def _mark_seeded(self) -> None:
        assert self.report is not None
        async with tenant_session(self.ctx, self.w.sessions) as s:
            await EventRepository(s).append(
                self.ctx,
                type=SEEDED_EVENT,
                subject_type="tenant",
                subject_id=self.tenant_id,
                payload={"counts": dict(self.report.counts)},
            )

    def bump(self, key: str, n: int = 1) -> None:
        assert self.report is not None
        self.report.bump(key, n)

    # ---------------------------------------------------------------- people and master data

    async def _users(self) -> None:
        assert self.tenant_id is not None
        provisioning = ProvisioningService(self.w.sessions)
        for user in USERS[1:]:
            await provisioning.add_member(
                self.tenant_id,
                email=user.email,
                full_name=user.name,
                role=user.role,
                auth_provider="fake",
                auth_subject=user.subject,
            )
        self.bump("users", len(USERS))

    async def _parties(self) -> None:
        existing = {
            p["legal_name"]: p["id"]
            for p in (await self.api.get("parties", limit=200, include_inactive=True))["items"]
        }
        for p in PARTIES:
            party_id = existing.get(p.legal_name)
            if party_id is None:
                body: dict[str, Any] = {
                    "legal_name": p.legal_name,
                    "display_name": p.display_name,
                    "roles": list(p.roles),
                    "country": p.country,
                    "email_domains": [p.domain],
                }
                if p.currency:
                    body["default_currency"] = p.currency
                if p.terms_days is not None:
                    body["payment_terms_days"] = p.terms_days
                if p.preferred_channel:
                    body["preferred_channel"] = p.preferred_channel
                if p.language:
                    body["language"] = p.language
                party_id = (await self.api.post("parties", body))["id"]
                self.bump("parties")
            self.parties[p.key] = party_id
            have = {c["email"] for c in await self.api.get(f"parties/{party_id}/contacts")}
            for c in p.contacts:
                if c.email in have:
                    continue
                contact: dict[str, Any] = {
                    "name": c.name,
                    "email": c.email,
                    "is_primary": c.primary,
                }
                for key in ("title", "whatsapp", "preferred_channel", "language"):
                    if getattr(c, key):
                        contact[key] = getattr(c, key)
                await self.api.post(f"parties/{party_id}/contacts", contact)
                self.bump("contacts")
            self.contacts[p.key] = await self.api.get(f"parties/{party_id}/contacts")

    async def _products(self) -> None:
        existing = {p["sku"]: p["id"] for p in (await self.api.get("products", limit=200))["items"]}
        for prod in PRODUCTS:
            pid = existing.get(prod.sku)
            if pid is None:
                body: dict[str, Any] = {
                    "sku": prod.sku,
                    "name": prod.name,
                    "category": prod.category,
                    "hs_code": prod.hs_code,
                    "hs_country": "IN",
                    "unit": prod.unit,
                    "default_packing": prod.packing,
                    "origin_country": "IN",
                    "is_dg": prod.is_dg,
                    "attributes": dict(prod.attributes),
                }
                pid = (await self.api.post("products", body))["id"]
                self.bump("products")
            self.products[prod.key] = pid

    # ---------------------------------------------------------------- numbering

    async def set_next(self, key: str, value: int) -> None:
        """Pin the next number of a series so refs match the prototype (EXP-0384, QT-26-114)."""
        template, reset = DEFAULT_SERIES[key]
        async with tenant_session(self.ctx, self.w.sessions) as s:
            service = NumberingService(
                self.ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=4
            )
            await service.upsert(
                key,
                NumberingSeriesWrite(template=template, reset=reset, next_value=value),
                expected_version=None,
            )
            # Pin the current period too, or the first number of a new period restarts at 1.
            series = await NumberingRepository(s).get_by_key(key, lock=True)
            assert series is not None
            series.period_label = period_label(reset, clock.now().date(), 4)
            await NumberingRepository(s).flush()

    async def _numbering_defaults(self) -> None:
        async with tenant_session(self.ctx, self.w.sessions) as s:
            await NumberingService(
                self.ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=4
            ).ensure_defaults()

    # ---------------------------------------------------------------- orders

    def lane_line(self, lane: Lane, *, priced: bool = True) -> dict[str, Any]:
        prod = next(p for p in PRODUCTS if p.key == lane.product)
        line: dict[str, Any] = {
            "product_id": self.products[prod.key],
            "description": prod.name,
            "quantity": str(lane.quantity),
            "unit": prod.unit,
            "packing": prod.packing,
        }
        if priced:
            line["unit_price"] = str(prod.unit_price)
        return line

    async def _orders(self) -> None:
        """RFQ-0229 ..., the sales orders behind invoiced shipments (PI/26-27/075 ...) and the
        prototype's QT-26-114 -> PI/26-27/088 for Rhein Chemie (shipment EXP-0409)."""
        existing_req = {
            r["ref"] for r in (await self.api.get("orders/requirements", limit=200))["items"]
        }
        for i, (customer, product, qty, port, incoterm, place) in enumerate(RFQS):
            ref = f"RFQ-{RFQ_FIRST + i:04d}"
            if ref in existing_req:
                continue
            await self.set_next("rfq", RFQ_FIRST + i)
            prod = next(p for p in PRODUCTS if p.key == product)
            lane = next(ln for ln in LANES.values() if ln.pod == port)
            await self.api.post(
                "orders/requirements",
                {
                    "customer_id": self.parties[customer],
                    "source_channel": "email",
                    "received_at": _iso(self.now - timedelta(days=6 - i, hours=3)),
                    "incoterm": incoterm,
                    "incoterm_place": place,
                    "destination_country": lane.destination_country,
                    "destination_port": port,
                    "payment_terms": "30 days from BL",
                    "documents_requested": ["Certificate of origin"],
                    "lines": [{"description": prod.name, "quantity": qty, "unit": prod.unit}],
                },
            )
            self.bump("requirements")

        existing_so = {
            so["customer_po_number"]: so
            for so in (await self.api.get("orders/sales-orders", limit=200))["items"]
            if so.get("customer_po_number")
        }
        ordered = [s for s in SHIPMENTS if s.from_order and s.number != 409]
        await self.set_next("proforma", PI_SEQ - len(ordered))
        for spec in ordered:
            po = f"PO-{spec.ref}"
            so = existing_so.get(po)
            if so is None:
                so = await self._sales_order(spec, po)
            self.orders[spec.number] = so

        # The prototype's quotation: QT-26-114 to Rhein Chemie, accepted -> PI/26-27/088.
        po = "PO-RC-2611"
        so = existing_so.get(po)
        if so is None:
            await self.set_next("quotation", QUOTATION_SEQ)
            await self.set_next("proforma", PI_SEQ)
            lane = LANES["dg_ham"]
            q = await self.api.post(
                "orders/quotations",
                {
                    "customer_id": self.parties["rhein"],
                    "currency": "EUR",
                    "incoterm": "CIF",
                    "incoterm_place": "Hamburg",
                    "valid_until": (self.today + timedelta(days=20)).isoformat(),
                    "lines": [{**self.lane_line(lane), "unit_price": "0.9800"}],
                    **self.charges("CIF"),
                },
            )
            await self.api.post(f"orders/quotations/{q['id']}/transitions", {"to": "sent"})
            accepted = await self.api.post(
                f"orders/quotations/{q['id']}/accept",
                {"customer_po_number": po, "payment_method": "open_account"},
            )
            so = accepted["sales_order"]
            so = await self.api.post(
                f"orders/sales-orders/{so['id']}/transitions", {"to": "confirmed"}
            )
            self.bump("quotations")
            self.bump("sales_orders")
        self.orders[409] = so

    @staticmethod
    def charges(incoterm: str) -> dict[str, str]:
        """Freight (C-terms) and insurance (CIF/CIP) the seller pays: on the PI and invoice."""
        out: dict[str, str] = {}
        if incoterm in ("CFR", "CIF", "CPT", "CIP"):
            out["freight_amount"] = "2150.00"
        if incoterm in ("CIF", "CIP"):
            out["insurance_amount"] = "85.00"
        return out

    async def _sales_order(self, spec: DemoShipment, po: str) -> dict[str, Any]:
        lane = LANES[spec.lane]
        party = next(p for p in PARTIES if p.key == lane.customer)
        so = await self.api.post(
            "orders/sales-orders",
            {
                "customer_id": self.parties[lane.customer],
                "currency": "EUR" if party.currency == "EUR" else "USD",
                "incoterm": lane.incoterm,
                "incoterm_place": lane.incoterm_place,
                "payment_method": lane.payment_method,
                "customer_po_number": po,
                "customer_po_date": (self.today + timedelta(days=spec.etd_days - 30)).isoformat(),
                "lines": [self.lane_line(lane)],
                **self.charges(lane.incoterm),
            },
        )
        so = await self.api.post(
            f"orders/sales-orders/{so['id']}/issue-proforma", expect=(200, 201)
        )
        so = await self.api.post(f"orders/sales-orders/{so['id']}/transitions", {"to": "confirmed"})
        self.bump("sales_orders")
        return dict(so)

    # ---------------------------------------------------------------- shipments

    async def _shipments(self) -> None:
        existing = {s["ref"]: s for s in (await self.api.get("shipments", limit=200))["items"]}
        for spec in SHIPMENTS:
            found = existing.get(spec.ref)
            if found is not None:
                # The list row is a summary; later steps need the detail (current booking).
                self.shipments[spec.number] = await self.api.get(f"shipments/{found['id']}")
                continue
            await self.set_next("shipment", spec.number)
            self.shipments[spec.number] = await self._shipment(spec)
            self.bump("shipments")
        assert FIRST_SHIPMENT in self.shipments

    def dates(self, spec: DemoShipment) -> tuple[datetime, datetime]:
        etd = _at(self.today + timedelta(days=spec.etd_days), 14)
        return etd, etd + timedelta(days=spec.transit_days)

    async def _shipment(self, spec: DemoShipment) -> dict[str, Any]:
        lane = LANES[spec.lane]
        prod = next(p for p in PRODUCTS if p.key == lane.product)
        party = next(p for p in PARTIES if p.key == lane.customer)
        etd, eta = self.dates(spec)
        net = lane.quantity if prod.unit == "KGM" else lane.gross_per_package * lane.packages
        gross = (lane.gross_per_package * lane.packages).quantize(Decimal("0.001"))
        if prod.unit == "KGM":
            gross = max(gross, (net * Decimal("1.03")).quantize(Decimal("0.001")))
        package = {"acetone": "DR", "ethyl": "WA", "yarn": "BL", "flange": "PX", "cumin": "BG",
                   "turmeric": "JT", "paracetamol": "DR", "tiles": "PX"}[prod.key]  # fmt: skip
        line_fields: dict[str, Any] = {
            "hs_code": prod.hs_code,
            "packages_count": lane.packages,
            "package_type": package,
            "net_weight": str(net if prod.unit == "KGM" else (gross * Decimal("0.95"))),
            "gross_weight": str(gross),
            "weight_unit": "KGM",
        }
        order = self.orders.get(spec.number)
        if order is not None:
            shipment = await self.api.post(
                f"orders/sales-orders/{order['id']}/shipments",
                {"pol": lane.pol, "pod": lane.pod, "origin_country": "IN"},
            )
            shipment = await self.api.patch(
                f"shipments/{shipment['id']}",
                {"consignee_text": party.legal_name, "etd": _iso(etd), "eta": _iso(eta)},
                shipment["version"],
            )
            for ln in await self.api.get(f"shipments/{shipment['id']}/lines"):
                await self.api.patch(
                    f"shipments/{shipment['id']}/lines/{ln['id']}", line_fields, ln.get("version")
                )
        else:
            value = (lane.quantity * prod.unit_price).quantize(Decimal("0.01"))
            shipment = await self.api.post(
                "shipments",
                {
                    "customer_id": self.parties[lane.customer],
                    "consignee_text": party.legal_name,
                    "origin_country": "IN",
                    "destination_country": lane.destination_country,
                    "pol": lane.pol,
                    "pod": lane.pod,
                    "incoterm": lane.incoterm,
                    "incoterm_place": lane.incoterm_place,
                    "payment_method": lane.payment_method,
                    "etd": _iso(etd),
                    "eta": _iso(eta),
                },
            )
            await self.api.post(
                f"shipments/{shipment['id']}/lines",
                {
                    "product_id": self.products[prod.key],
                    "description": prod.name,
                    "quantity": str(lane.quantity),
                    "quantity_unit": prod.unit,
                    "value_amount": str(value),
                    "value_currency": "EUR" if party.currency == "EUR" else "USD",
                    **line_fields,
                },
            )
        sid = shipment["id"]
        await self._advance(spec, sid, lane, etd, eta)
        return dict(await self.api.get(f"shipments/{sid}"))

    async def to(self, sid: str, track: str, state: str, reason: str | None = None) -> None:
        """Move a status track by hand (ADR 0071); most moves follow from recorded facts."""
        body: dict[str, Any] = {"track": track, "to": state}
        if reason:
            body["reason"] = reason
        await self.api.post(f"shipments/{sid}/transitions", body)

    async def milestone(self, sid: str, code: str, at: datetime) -> None:
        await self.api.post(
            f"shipments/{sid}/milestones", {"code": code, "actual_at": _iso(at)}, expect=(200, 201)
        )

    async def waive_outstanding(self, sid: str, *, all_mandatory: bool = False) -> None:
        """Waive what blocks the customs filing, or every mandatory document not approved yet
        (the full set, before it is presented to the bank)."""
        reqs = await self.api.get(f"shipments/{sid}/requirements")
        codes = list(reqs["outstanding_for_customs"])
        if all_mandatory:
            codes = [
                d["document_type_code"]
                for d in reqs["documents"]
                if d["level"] == "mandatory" and d["status"] not in ("approved", "waived")
            ]
        for code in codes:
            await self.api.post(
                f"shipments/{sid}/requirements/{code}/waive", {"reason": WAIVE_REASON}
            )

    async def _advance(
        self, spec: DemoShipment, sid: str, lane: Lane, etd: datetime, eta: datetime
    ) -> None:
        """Drive the shipment as people would: record facts (booking, milestones, waivers) and
        let the coordinator derive the status tracks; move a track by hand only where nothing
        records the fact yet (drafting started, the declaration filed)."""
        target = "docs" if spec.progress == "on_hold" else spec.progress
        goal = PROGRESS.index(target)
        if goal == 0:
            return
        confirmed = not (spec.progress == "booking" and spec.number % 2 == 1)
        prefix = CARRIER_PREFIX[lane.carrier]
        dg = lane.product in ("acetone", "ethyl")
        booking: dict[str, Any] = {
            "carrier_id": self.parties[lane.carrier],
            "forwarder_id": self.parties["bluewave"],
            "booking_number": f"{prefix}{spec.number}{self.rng.randint(10000, 99999)}",
            "vessel_name": self.rng.choice(VESSELS[lane.carrier]),
            "voyage_no": f"{self.rng.randint(100, 999)}{self.rng.choice('EWNS')}",
            "etd": _iso(etd),
            "eta": _iso(eta),
            "si_cutoff": _iso(etd - timedelta(hours=46)),
            "vgm_cutoff": _iso(etd - timedelta(hours=34)),
            "cy_cutoff": _iso(etd - timedelta(hours=22)),
            "status": "confirmed" if confirmed else "requested",
        }
        if dg:
            booking["dg_cutoff"] = _iso(etd - timedelta(hours=70))
        made = await self.api.post(f"shipments/{sid}/bookings", booking)
        if confirmed:
            from evals.synth.master import container_number

            await self.api.post(
                f"shipments/{sid}/containers",
                {
                    "booking_id": made["id"],
                    "container_number": container_number(self.rng, owner=prefix),
                    "size_type": lane.equipment,
                    "seal_numbers": [f"SL{self.rng.randint(1000000, 9999999)}"],
                },
            )
        if goal == 1:
            return
        await self.to(sid, "documents", "in_progress")
        if spec.progress == "on_hold":
            await self.to(sid, "shipment", "on_hold", spec.hold_reason)
            return
        if goal == 2:
            return
        await self.waive_outstanding(sid)
        await self.to(sid, "regulatory", "filed")
        if goal == 3:
            return
        await self.milestone(sid, "CUSTOMS_CLEARED", etd - timedelta(hours=20))
        if spec.tracked:
            return  # the carrier's events sail it (see DemoFlows.tracking)
        await self.milestone(sid, "SAILED", etd + timedelta(hours=3))
        if goal == 4:
            return
        await self.milestone(sid, "ARRIVED", eta)
        if goal == 5:
            return
        await self.waive_outstanding(sid, all_mandatory=True)
        await self.milestone(sid, "DOCS_TO_BANK", etd + timedelta(days=4))
        if goal == 6:
            return
        await self.milestone(sid, "DELIVERED", eta + timedelta(days=3))
        # Closing waits for the money and the e-BRC (DemoFlows.closing).

    # ---------------------------------------------------------------- #60 LUT for the invoices
    async def _lut(self) -> None:
        """The demo exports under LUT (the IN pack's default export treatment), so the company holds
        a live LUT for this financial year (1 Apr - 31 Mar) before it issues invoices (#60's
        finalise checks). Synthetic ARN; filed once."""
        if (await self.api.get("registrations", type_code="LUT"))["items"]:
            return
        fy_end = date(self.today.year + (1 if self.today.month >= 4 else 0), 3, 31)
        await self.api.post(
            "registrations",
            {"type_code": "LUT", "number": "AD2703260000301", "valid_to": fy_end.isoformat()},
        )

    # ---------------------------------------------------------------- invoices and payments

    async def _invoices_and_payments(self) -> None:
        """INV/26-27/0301 ... with ageing, and payments: settled in full, one short by bank
        charges (the walkthrough's matched payment), one partial, one not yet allocated."""
        existing = {
            i["ref"]: i
            for i in (await self.api.get("invoices", limit=200, user="finance"))["items"]
        }
        invoiced = [s for s in SHIPMENTS if s.invoice_days is not None]
        for n, spec in enumerate(invoiced):
            ref_prefix = "INV/"
            found = next(
                (
                    i
                    for i in existing.values()
                    if i["shipment_id"] == self.shipments[spec.number]["id"]
                ),
                None,
            )
            if found is None:
                await self.set_next("invoice", INVOICE_FIRST + n)
                assert spec.invoice_days is not None
                body: dict[str, Any] = {
                    "sales_order_id": self.orders[spec.number]["id"],
                    "shipment_id": self.shipments[spec.number]["id"],
                    "issue_date": (self.today + timedelta(days=spec.invoice_days)).isoformat(),
                }
                if spec.due_days is not None:
                    body["due_date"] = (self.today + timedelta(days=spec.due_days)).isoformat()
                found = await self.api.post("invoices", body, user="finance")
                self.bump("invoices")
            assert found["ref"].startswith(ref_prefix)
            self.invoices[spec.number] = found

        payments = await self.api.get("payments", limit=200, user="finance")
        if payments["items"]:
            return
        # Paid in full: EXP-0384 (closed).
        await self._pay(384, self.invoices[384]["total_amount"], allocate=True)
        # EXP-0385: short by USD 45.00 bank charges, matched (the walkthrough's example).
        total = Decimal(self.invoices[385]["total_amount"])
        await self._pay(385, str(total - Decimal("45")), allocate=True)
        # EXP-0387: a part payment against an invoice 61-90 days overdue.
        half = (Decimal(self.invoices[387]["total_amount"]) / 2).quantize(Decimal("0.01"))
        await self._pay(387, str(half), allocate=True)
        # A remittance that arrived without a usable reference: waiting to be matched.
        await self._pay(390, self.invoices[390]["total_amount"], allocate=False, reference=False)

    async def _pay(
        self, number: int, amount: str, *, allocate: bool, reference: bool = True
    ) -> dict[str, Any]:
        inv = self.invoices[number]
        lane = LANES[next(s.lane for s in SHIPMENTS if s.number == number)]
        party = next(p for p in PARTIES if p.key == lane.customer)
        payment = await self.api.post(
            "payments",
            {
                "amount": amount,
                "currency": inv["currency"],
                "value_date": (self.today - timedelta(days=3)).isoformat(),
                "payer_party_id": self.parties[lane.customer],
                "remitter_text": f"{party.legal_name.upper()} {inv['ref'] if reference else ''}",
                "bank_reference": f"SYN-UTR-{number:04d}",
                "source": "manual",
            },
            user="finance",
        )
        self.bump("payments")
        if not allocate:
            return dict(payment)
        suggestions = await self.api.get(f"payments/{payment['id']}/suggestions", user="finance")
        best = suggestions["suggestions"][0]
        await self.api.post(
            f"payments/{payment['id']}/allocate",
            {
                "lines": [
                    {
                        "invoice_id": x["invoice_id"],
                        "amount": x["amount"],
                        "bank_charges": x["bank_charges"],
                    }
                    for x in best["lines"]
                ]
            },
            user="finance",
            expect=(200,),
        )
        return dict(payment)


VESSELS: dict[str, tuple[str, ...]] = {
    "hapag": ("SYN HAMBURG EXPRESS", "SYN SAVANNAH EXPRESS"),
    "maersk": ("SYN MAERSK KOLKATA", "SYN MAERSK SELETAR"),
    "msc": ("SYN MSC AURORA", "SYN MSC LORETO"),
    "cma": ("SYN CMA CGM VOLGA", "SYN CMA CGM ARGENTINA"),
    "one": ("SYN ONE COMMITMENT", "SYN ONE HARMONY"),
}


async def seed_demo(
    sessions: SessionMaker,
    *,
    storage: ObjectStorage | None = None,
    now: datetime | None = None,
    world: DemoWorld | None = None,
    only: set[str] | None = None,  # --- #237 seed modules: run just these modules
) -> list[DemoReport]:
    """Seed both demo workspaces; returns one report per workspace."""
    from app.seed.demo_eu import NordhafenSeeder

    w = world or DemoWorld(sessions, storage=storage)
    reports = [await MeridianSeeder(w, now=now).run()]
    reports.append(await NordhafenSeeder(w, now=now).run())
    # --- #242 more workspaces: Harbourline (HK), Lakeshore (US), Gulfgate (AE)
    from app.seed.demo_ae import GulfgateSeeder
    from app.seed.demo_hk import HarbourlineSeeder
    from app.seed.demo_us import LakeshoreSeeder

    for seeder in (HarbourlineSeeder, LakeshoreSeeder, GulfgateSeeder):
        reports.append(await seeder(w, now=now).run())
    # --- end #242
    # --- #237 seed modules: after the core seeders, in registry order
    from app.seed.modules.runner import run_modules
    from app.seed.modules.workspaces import resolve_workspaces

    workspaces = await resolve_workspaces(w.sessions)
    by_tenant = {ws.tenant_id: ws.key for ws in workspaces}
    done = await run_modules(w, workspaces, only=only, now=now)
    for report in reports:
        key = by_tenant.get(report.tenant_id)
        for module, per_ws in done.items():
            if key in per_ws:
                report.modules[module] = per_ws[key]
    return reports


__all__ = ["AppError", "DemoReport", "DemoSeedError", "DemoWorld", "MeridianSeeder", "seed_demo"]
