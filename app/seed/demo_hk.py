"""#242 more demo workspaces: Harbourline Trading Ltd (Hong Kong merchant trader).

This module also holds the small shared seeder the Lakeshore (`demo_us`) and Gulfgate (`demo_ae`)
workspaces use: a workspace is described by a `SmallWorkspace` (people, parties, products, orders,
shipments) and `SmallWorkspaceSeeder` provisions it and drives the real API as its owner, like
`NordhafenSeeder`. Everything is synthetic: `.example` domains, made-up companies and people.
Idempotent: a finished workspace carries a `demo.seeded` event; an interrupted run resumes by
looking each record up again (parties by name, products by SKU, orders by PO number or tag,
shipments by tag) and by reading how far a shipment has got before moving it on.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.core import clock
from app.core.constants import ActorType, Role, TradeRole
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from app.schemas.auth import TenantProvision
from app.seed.demo import SEEDED_EVENT, DemoClient, DemoReport, DemoWorld, _iso
from app.services.provisioning_service import ProvisioningService

TAG = "demo242"


@dataclass(frozen=True)
class PersonSpec:
    key: str  # "owner" | "ops" | "finance": the auth subject is `<prefix><key>`
    name: str
    email: str
    role: Role


@dataclass(frozen=True)
class PartySpec:
    name: str
    roles: tuple[str, ...]
    country: str
    domain: str
    contact: tuple[str, str] | None = None  # (name, mailbox before the domain)
    currency: str | None = None
    terms_days: int | None = None
    credit: str | None = None  # credit limit in the party's currency


@dataclass(frozen=True)
class ProductSpec:
    sku: str
    name: str
    category: str
    hs_code: str
    hs_country: str
    unit: str
    origin: str
    price: str  # selling or buying price per unit


@dataclass(frozen=True)
class OrderSpec:
    key: str  # "1".."3"
    party: str  # customer (sales order) or supplier (purchase order)
    sku: str
    quantity: str
    price: str
    currency: str
    incoterm: str
    place: str
    flow: str = "direct"


@dataclass(frozen=True)
class ShipmentSpec:
    key: str
    order: str | None  # a sales order key; None: not built from an order (imports)
    party: str  # the shipment's customer (exports) or supplier (imports)
    sku: str
    quantity: str
    value: str
    origin: str
    destination: str
    pol: str
    pod: str
    incoterm: str
    place: str
    progress: str  # "planning" | "at_sea" | "arrived"
    etd_days: int
    transit_days: int
    carrier: str
    forwarder: str
    vessel: str
    flow: str = "direct"
    note: str = ""


@dataclass(frozen=True)
class SmallWorkspace:
    key: str
    name: str
    slug: str
    org: str
    prefix: str
    country: str
    currency: str
    timezone: str
    trade_roles: tuple[TradeRole, ...]
    fiscal_year_start_month: int
    direction: str  # "export" (sales orders) or "import" (purchase orders)
    people: tuple[PersonSpec, ...]
    parties: tuple[PartySpec, ...]
    products: tuple[ProductSpec, ...]
    orders: tuple[OrderSpec, ...]
    shipments: tuple[ShipmentSpec, ...]


class SmallWorkspaceSeeder:
    spec: SmallWorkspace

    def __init__(self, world: DemoWorld, *, now: datetime | None = None) -> None:
        self.w = world
        self.now = (now or clock.now()).replace(microsecond=0)
        self.parties: dict[str, str] = {}
        self.products: dict[str, str] = {}
        self.orders: dict[str, dict[str, Any]] = {}
        self.report: DemoReport

    # ------------------------------------------------------------------ run

    async def run(self) -> DemoReport:
        spec = self.spec
        owner = spec.people[0]
        provisioning = ProvisioningService(self.w.sessions)
        tenant_id, _ = await provisioning.provision(
            TenantProvision(
                name=spec.name,
                slug=spec.slug,
                country=spec.country,
                base_currency=spec.currency,
                timezone=spec.timezone,
                trade_roles=list(spec.trade_roles),
                external_org_id=spec.org,
                owner_email=owner.email,
                owner_name=owner.name,
                owner_auth_provider="fake",
                owner_auth_subject=f"{spec.prefix}{owner.key}",
            ),
            fiscal_year_start_month=spec.fiscal_year_start_month,
        )
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        self.report = DemoReport(tenant_id, spec.slug, already_seeded=False)
        async with tenant_session(ctx, self.w.sessions) as s:
            self.report.already_seeded = await EventRepository(s).exists_of_type(SEEDED_EVENT)
        if self.report.already_seeded:
            return self.report
        for person in spec.people[1:]:
            await provisioning.add_member(
                tenant_id,
                email=person.email,
                full_name=person.name,
                role=person.role,
                auth_provider="fake",
                auth_subject=f"{spec.prefix}{person.key}",
            )
        self.api: DemoClient = self.w.client(spec.org, spec.prefix)
        try:
            await self.api.post("rule-packs/install-starter", expect=(200,))
            await self._parties()
            await self._products()
            await self._orders()
            await self._shipments()
        finally:
            await self.api.http.aclose()
        async with tenant_session(ctx, self.w.sessions) as s:
            await EventRepository(s).append(
                ctx,
                type=SEEDED_EVENT,
                subject_type="tenant",
                subject_id=tenant_id,
                payload={"counts": dict(self.report.counts)},
            )
        return self.report

    # ------------------------------------------------------------------ masters

    async def _parties(self) -> None:
        existing = {
            p["legal_name"]: p["id"]
            for p in (await self.api.get("parties", limit=200, include_inactive=True))["items"]
        }
        for p in self.spec.parties:
            party_id = existing.get(p.name)
            if party_id is None:
                body: dict[str, Any] = {
                    "legal_name": p.name,
                    "roles": list(p.roles),
                    "country": p.country,
                    "email_domains": [p.domain],
                }
                if p.currency:
                    body["default_currency"] = p.currency
                if p.terms_days is not None:
                    body["payment_terms_days"] = p.terms_days
                if p.credit and p.currency:
                    body["credit_limit_amount"] = p.credit
                    body["credit_limit_currency"] = p.currency
                party_id = (await self.api.post("parties", body))["id"]
                self.report.bump("parties")
            self.parties[p.name] = str(party_id)
            if p.contact is not None:
                email = f"{p.contact[1]}@{p.domain}"
                have = {c["email"] for c in await self.api.get(f"parties/{party_id}/contacts")}
                if email not in have:
                    await self.api.post(
                        f"parties/{party_id}/contacts",
                        {"name": p.contact[0], "email": email, "is_primary": True},
                    )

    async def _products(self) -> None:
        existing = {p["sku"]: p["id"] for p in (await self.api.get("products", limit=200))["items"]}
        for prod in self.spec.products:
            pid = existing.get(prod.sku)
            if pid is None:
                pid = (
                    await self.api.post(
                        "products",
                        {
                            "sku": prod.sku,
                            "name": prod.name,
                            "category": prod.category,
                            "hs_code": prod.hs_code,
                            "hs_country": prod.hs_country,
                            "unit": prod.unit,
                            "origin_country": prod.origin,
                        },
                    )
                )["id"]
                self.report.bump("products")
            self.products[prod.sku] = str(pid)

    def _product(self, sku: str) -> ProductSpec:
        return next(p for p in self.spec.products if p.sku == sku)

    # ------------------------------------------------------------------ orders

    def _tag(self, kind: str, key: str) -> str:
        return f"[{TAG}:{self.spec.key}:{kind}{key}]"

    def _line(self, o: OrderSpec) -> dict[str, Any]:
        prod = self._product(o.sku)
        return {
            "product_id": self.products[o.sku],
            "description": prod.name,
            "quantity": o.quantity,
            "unit": prod.unit,
            "unit_price": o.price,
        }

    async def _orders(self) -> None:
        if self.spec.direction == "import":
            await self._purchase_orders()
        else:
            await self._sales_orders()

    async def _sales_orders(self) -> None:
        existing = {
            so["customer_po_number"]: so
            for so in (await self.api.get("orders/sales-orders", limit=200))["items"]
            if so.get("customer_po_number")
        }
        for o in self.spec.orders:
            po = f"PO-{self.spec.key[:3].upper()}-{o.key}"
            so = existing.get(po)
            if so is None:
                so = await self.api.post(
                    "orders/sales-orders",
                    {
                        "customer_id": self.parties[o.party],
                        "currency": o.currency,
                        "incoterm": o.incoterm,
                        "incoterm_place": o.place,
                        "payment_method": "open_account",
                        "payment_terms": "30 days from bill of lading",
                        "trade_flow": o.flow,
                        "customer_po_number": po,
                        "customer_po_date": (self.now.date() - timedelta(days=40)).isoformat(),
                        "lines": [self._line(o)],
                        "notes": f"Synthetic demo order {self._tag('so', o.key)}",
                    },
                )
                self.report.bump("sales_orders")
            if so["status"] == "draft":
                so = await self.api.post(
                    f"orders/sales-orders/{so['id']}/issue-proforma", expect=(200, 201)
                )
            if so["status"] != "confirmed":
                so = await self.api.post(
                    f"orders/sales-orders/{so['id']}/transitions", {"to": "confirmed"}
                )
            self.orders[o.key] = dict(so)

    async def _purchase_orders(self) -> None:
        existing = {
            r["notes"]: r
            for r in (await self.api.get("orders/purchase-orders", limit=200))["items"]
            if r.get("notes")
        }
        for i, o in enumerate(self.spec.orders):
            note = f"Synthetic demo order {self._tag('po', o.key)}"
            po = existing.get(note)
            if po is None:
                prod = self._product(o.sku)
                supplier = next(p for p in self.spec.parties if p.name == o.party)
                po = await self.api.post(
                    "orders/purchase-orders",
                    {
                        "supplier_id": self.parties[o.party],
                        "trade_direction": "import",
                        "trade_flow": o.flow,
                        "currency": o.currency,
                        "incoterm": o.incoterm,
                        "incoterm_place": o.place,
                        "origin_country": supplier.country,
                        "destination_country": self.spec.country,
                        "transport_mode": "sea",
                        "order_date": (self.now.date() - timedelta(days=35)).isoformat(),
                        "cargo_ready_date": (self.now.date() + timedelta(days=10)).isoformat(),
                        "notes": note,
                        "lines": [
                            {
                                "product_id": self.products[o.sku],
                                "description": prod.name,
                                "quantity": o.quantity,
                                "unit": prod.unit,
                                "unit_price": o.price,
                            }
                        ],
                    },
                )
                self.report.bump("purchase_orders")
            if i < 2 and po["status"] == "draft":  # two issued, the last one still a draft
                await self.api.post(
                    f"orders/purchase-orders/{po['id']}/transitions", {"to": "issued"}
                )

    # ------------------------------------------------------------------ shipments

    async def _shipments(self) -> None:
        by_tag: dict[str, dict[str, Any]] = {}
        by_order: dict[str, dict[str, Any]] = {}
        for row in (await self.api.get("shipments", limit=200))["items"]:
            detail = await self.api.get(f"shipments/{row['id']}")
            if detail.get("sales_order_id"):
                by_order[str(detail["sales_order_id"])] = detail
            for s in self.spec.shipments:
                if self._tag("sh", s.key) in (detail.get("notes") or ""):
                    by_tag[s.key] = detail
        for s in self.spec.shipments:
            shipment = by_tag.get(s.key)
            if shipment is None and s.order is not None:
                # A crash between the POST and the tagging PATCH leaves an untagged shipment of
                # this order: finish it instead of creating a second one.
                shipment = by_order.get(str(self.orders[s.order]["id"]))
                if shipment is not None:
                    shipment = await self._tag_order_shipment(s, shipment)
            if shipment is None:
                shipment = await self._create(s)
                self.report.bump("shipments")
            elif s.order is None and not shipment.get("lines"):
                await self._add_line(s, str(shipment["id"]))
                shipment = dict(await self.api.get(f"shipments/{shipment['id']}"))
            await self._advance(s, shipment)

    def _dates(self, s: ShipmentSpec) -> tuple[datetime, datetime]:
        etd = self.now + timedelta(days=s.etd_days)
        return etd, etd + timedelta(days=s.transit_days)

    def _note(self, s: ShipmentSpec) -> str:
        return f"Synthetic demo shipment {self._tag('sh', s.key)}. {s.note}".strip()

    async def _tag_order_shipment(self, s: ShipmentSpec, made: dict[str, Any]) -> dict[str, Any]:
        etd, eta = self._dates(s)
        patched = await self.api.patch(
            f"shipments/{made['id']}",
            {
                "trade_flow": s.flow,
                "consignee_text": s.party,
                "forwarder_id": self.parties[s.forwarder],
                "etd": _iso(etd),
                "eta": _iso(eta),
                "notes": self._note(s),
            },
            made["version"],
        )
        return dict(await self.api.get(f"shipments/{patched['id']}"))

    async def _add_line(self, s: ShipmentSpec, sid: str) -> None:
        prod = self._product(s.sku)
        currency = next(o.currency for o in self.spec.orders if o.key == s.key)
        await self.api.post(
            f"shipments/{sid}/lines",
            {
                "product_id": self.products[s.sku],
                "description": prod.name,
                "hs_code": prod.hs_code,
                "quantity": s.quantity,
                "quantity_unit": prod.unit,
                "value_amount": s.value,
                "value_currency": currency,
            },
        )

    async def _create(self, s: ShipmentSpec) -> dict[str, Any]:
        etd, eta = self._dates(s)
        party = self.parties[s.party]
        if s.order is not None:
            made = await self.api.post(
                f"orders/sales-orders/{self.orders[s.order]['id']}/shipments",
                {"pol": s.pol, "pod": s.pod, "origin_country": s.origin},
            )
            return await self._tag_order_shipment(s, made)
        made = await self.api.post(
            "shipments",
            {
                "trade_direction": "import",
                "trade_flow": s.flow,
                "customer_id": party,
                "shipper_id": party,
                "forwarder_id": self.parties[s.forwarder],
                "origin_country": s.origin,
                "destination_country": s.destination,
                "pol": s.pol,
                "pod": s.pod,
                "incoterm": s.incoterm,
                "incoterm_place": s.place,
                "payment_method": "open_account",
                "etd": _iso(etd),
                "eta": _iso(eta),
                "notes": self._note(s),
            },
        )
        await self._add_line(s, str(made["id"]))
        return dict(await self.api.get(f"shipments/{made['id']}"))

    async def _advance(self, s: ShipmentSpec, shipment: dict[str, Any]) -> None:
        """Record the facts people would (booking, waivers, milestones) and move a track by hand
        only where nothing records the fact: as `NordhafenSeeder` and Meridian do."""
        if s.progress == "planning":
            return
        sid = str(shipment["id"])
        etd, eta = self._dates(s)
        if shipment.get("current_booking") is None:
            await self.api.post(
                f"shipments/{sid}/bookings",
                {
                    "carrier_id": self.parties[s.carrier],
                    "forwarder_id": self.parties[s.forwarder],
                    "booking_number": f"SYN{uuid.uuid5(uuid.NAMESPACE_DNS, sid).hex[:8].upper()}",
                    "vessel_name": s.vessel,
                    "voyage_no": "301E",
                    "etd": _iso(etd),
                    "eta": _iso(eta),
                    "status": "confirmed",
                },
            )
        shipment = await self.api.get(f"shipments/{sid}")
        if shipment["tracks"]["documents"]["state"] == "not_started":
            await self.api.post(
                f"shipments/{sid}/transitions", {"track": "documents", "to": "in_progress"}
            )
        reqs = await self.api.get(f"shipments/{sid}/requirements")
        for code in reqs["outstanding_for_customs"]:
            await self.api.post(
                f"shipments/{sid}/requirements/{code}/waive",
                {"reason": "Synthetic demo: handled outside EximFlow"},
            )
        if shipment["tracks"]["regulatory"]["state"] == "not_started":
            await self.api.post(
                f"shipments/{sid}/transitions", {"track": "regulatory", "to": "filed"}
            )
        done = {m["code"] for m in shipment["milestones"] if m.get("actual_at")}
        plan: list[tuple[str, datetime]] = []
        if self.spec.direction == "export":
            plan.append(("CUSTOMS_CLEARED", etd - timedelta(hours=20)))
        plan.append(("SAILED", etd + timedelta(hours=3)))
        if s.progress == "arrived":
            plan.append(("ARRIVED", eta))
        for code, at in plan:
            if code not in done:
                await self.api.post(
                    f"shipments/{sid}/milestones",
                    {"code": code, "actual_at": _iso(at)},
                    expect=(200, 201),
                )


# ---------------------------------------------------------------------------- Harbourline

HK_ORG = "org_demo_harbourline"
HK_SLUG = "harbourline-trading-demo"
_D = "harbourline-trading.example"

BRIGHTWAY = "Shenzhen Brightway Electronics Co., Ltd."
PEARL = "Dongguan Pearl Home Products Co., Ltd."
BINH = "Binh Duong Garment JSC"
HAIPHONG = "Hai Phong Furniture Works JSC"
PACIFIC = "Pacific Gateway Retail Inc."
ATLANTIC = "Atlantic Home Imports LLC"
RHEINLAND = "Rheinland Haushalt GmbH"
VICTORIA = "Victoria Harbour Logistics Ltd"
ORIENT = "Orient Pacific Lines Ltd"
KOWLOON = "Kowloon Demo Commercial Bank Ltd"

HARBOURLINE = SmallWorkspace(
    key="harbourline",
    name="Harbourline Trading Ltd",
    slug=HK_SLUG,
    org=HK_ORG,
    prefix="demo_hk_",
    country="HK",
    currency="HKD",
    timezone="Asia/Hong_Kong",
    trade_roles=(TradeRole.TRADER,),
    fiscal_year_start_month=4,
    direction="export",
    people=(
        PersonSpec("owner", "Mei-Ling Chan", f"meiling@{_D}", Role.OWNER),
        PersonSpec("ops", "Daniel Wong", f"daniel@{_D}", Role.OPS),
        PersonSpec("finance", "Anita Rao", f"anita@{_D}", Role.FINANCE),
    ),
    parties=(
        PartySpec(
            BRIGHTWAY,
            ("supplier",),
            "CN",
            "brightway-synth.example",
            ("Li Wen", "liwen"),
            "USD",
            30,
        ),
        PartySpec(
            PEARL,
            ("supplier",),
            "CN",
            "pearlhome-synth.example",
            ("Zhao Min", "zhaomin"),
            "USD",
            30,
        ),
        PartySpec(
            BINH, ("supplier",), "VN", "binhgarment-synth.example", ("Nguyen Hoa", "hoa"), "USD", 45
        ),
        PartySpec(
            HAIPHONG,
            ("supplier",),
            "VN",
            "haiphongfurniture-synth.example",
            ("Tran Bao", "bao"),
            "USD",
            45,
        ),
        PartySpec(
            PACIFIC,
            ("customer",),
            "US",
            "pacificgateway-synth.example",
            ("Ethan Brooks", "ethan"),
            "USD",
            30,
        ),
        PartySpec(
            ATLANTIC,
            ("customer",),
            "US",
            "atlantichome-synth.example",
            ("Olivia Grant", "olivia"),
            "USD",
            45,
        ),
        PartySpec(
            RHEINLAND,
            ("customer",),
            "DE",
            "rheinlandhaushalt-synth.example",
            ("Katrin Vogel", "katrin"),
            "USD",
            60,
        ),
        PartySpec(
            VICTORIA,
            ("freight_forwarder", "customs_broker"),
            "HK",
            "victoriaharbour-synth.example",
            ("Ivan Cheung", "ivan"),
        ),
        PartySpec(ORIENT, ("shipping_line",), "HK", "orientpacific-synth.example"),
        PartySpec(KOWLOON, ("bank",), "HK", "kowloonbank-synth.example"),
    ),
    products=(
        ProductSpec(
            "HL-LAMP-LED",
            "LED desk lamp, USB powered",
            "electronics",
            "940521",
            "HK",
            "PCE",
            "CN",
            "6.80",
        ),
        ProductSpec(
            "HL-EARBUD",
            "Wireless earbuds, Bluetooth 5.3",
            "electronics",
            "851830",
            "HK",
            "PCE",
            "CN",
            "11.20",
        ),
        ProductSpec(
            "HL-POWERBANK",
            "Lithium power bank 10000 mAh",
            "electronics",
            "850760",
            "HK",
            "PCE",
            "CN",
            "8.40",
        ),
        ProductSpec(
            "HL-MUG", "Stoneware coffee mug 350 ml", "ceramics", "691200", "HK", "PCE", "CN", "1.35"
        ),
        ProductSpec(
            "HL-TSHIRT", "Cotton crew-neck t-shirt", "textiles", "610910", "HK", "PCE", "VN", "2.45"
        ),
        ProductSpec(
            "HL-CHAIR",
            "Upholstered dining chair, beech frame",
            "other",
            "940161",
            "HK",
            "PCE",
            "VN",
            "38.00",
        ),
    ),
    orders=(
        OrderSpec(
            "1", PACIFIC, "HL-LAMP-LED", "4000", "7.90", "USD", "FOB", "Shenzhen", "merchant"
        ),
        OrderSpec(
            "2",
            RHEINLAND,
            "HL-TSHIRT",
            "12000",
            "2.95",
            "USD",
            "FOB",
            "Ho Chi Minh City",
            "transshipment",
        ),
        OrderSpec(
            "3", ATLANTIC, "HL-EARBUD", "6000", "13.10", "USD", "FOB", "Shenzhen", "merchant"
        ),
    ),
    shipments=(
        # Bought in China, sold in the US, never touching Hong Kong: merchant trade, direct.
        ShipmentSpec(
            "1",
            "1",
            PACIFIC,
            "HL-LAMP-LED",
            "4000",
            "31600.00",
            "CN",
            "US",
            "CNYTN",
            "USLAX",
            "FOB",
            "Shenzhen",
            "at_sea",
            -9,
            18,
            ORIENT,
            VICTORIA,
            "SYN ORIENT PIONEER",
            "merchant",
            "Direct CN to US.",
        ),
        # Vietnam to Germany on a through bill of lading, transshipped at Hong Kong (HKHKG).
        ShipmentSpec(
            "2",
            "2",
            RHEINLAND,
            "HL-TSHIRT",
            "12000",
            "35400.00",
            "VN",
            "DE",
            "VNSGN",
            "DEHAM",
            "FOB",
            "Ho Chi Minh City",
            "arrived",
            -34,
            30,
            ORIENT,
            VICTORIA,
            "SYN ORIENT HARMONY",
            "transshipment",
            "Transshipped via Hong Kong (HKHKG).",
        ),
        ShipmentSpec(
            "3",
            "3",
            ATLANTIC,
            "HL-EARBUD",
            "6000",
            "78600.00",
            "CN",
            "US",
            "CNYTN",
            "USNYC",
            "FOB",
            "Shenzhen",
            "planning",
            14,
            32,
            ORIENT,
            VICTORIA,
            "SYN ORIENT TIDE",
            "merchant",
            "Direct CN to US.",
        ),
    ),
)


class HarbourlineSeeder(SmallWorkspaceSeeder):
    spec = HARBOURLINE


__all__ = ["HARBOURLINE", "HarbourlineSeeder", "SmallWorkspace", "SmallWorkspaceSeeder"]
