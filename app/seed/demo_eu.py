"""The second, smaller demo workspace (ADR 0064): Nordhafen Handel GmbH, Hamburg, an importer into
the EU (EU pack, EUR, calendar fiscal year). It proves the other trade direction on the same model
and, next to Meridian Exports, tenant isolation: some names deliberately match Meridian's records.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from app.core import clock
from app.core.constants import ActorType, Role, TradeRole
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from app.schemas.auth import TenantProvision
from app.seed.demo import SEEDED_EVENT, DemoReport, DemoWorld, _iso
from app.seed.demo_data import EU_ORG, EU_SLUG
from app.services.provisioning_service import ProvisioningService

OWNER = ("Lena Hoffmann", "lena@nordhafen-handel.example")
OPS = ("Tobias Krause", "tobias@nordhafen-handel.example")
PREFIX = "demo_eu_"


class NordhafenSeeder:
    def __init__(self, world: DemoWorld, *, now: datetime | None = None) -> None:
        self.w = world
        self.now = (now or clock.now()).replace(microsecond=0)

    async def run(self) -> DemoReport:
        provisioning = ProvisioningService(self.w.sessions)
        tenant_id, _ = await provisioning.provision(
            TenantProvision(
                name="Nordhafen Handel GmbH",
                slug=EU_SLUG,
                country="DE",
                base_currency="EUR",
                timezone="Europe/Berlin",
                trade_roles=[TradeRole.IMPORTER],
                external_org_id=EU_ORG,
                owner_email=OWNER[1],
                owner_name=OWNER[0],
                owner_auth_provider="fake",
                owner_auth_subject=f"{PREFIX}owner",
            ),
            fiscal_year_start_month=1,
        )
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        report = DemoReport(tenant_id, EU_SLUG, already_seeded=False)
        async with tenant_session(ctx, self.w.sessions) as s:
            report.already_seeded = await EventRepository(s).exists_of_type(SEEDED_EVENT)
        if report.already_seeded:
            return report
        await provisioning.add_member(
            tenant_id,
            email=OPS[1],
            full_name=OPS[0],
            role=Role.OPS,
            auth_provider="fake",
            auth_subject=f"{PREFIX}ops",
        )
        api = self.w.client(EU_ORG, PREFIX)
        try:
            await api.post("rule-packs/install-starter", expect=(200,))
            # The Indian supplier has the same name as Meridian's own supplier: isolation.
            supplier = await self._party(
                api,
                {
                    "legal_name": "Gujarat Solvents Pvt. Ltd.",
                    "roles": ["supplier"],
                    "country": "IN",
                    "email_domains": ["gujaratsolvents-synth.example"],
                    "default_currency": "EUR",
                    "payment_terms_days": 30,
                },
                ("Hitesh Patel", "hitesh@gujaratsolvents-synth.example"),
            )
            forwarder = await self._party(
                api,
                {
                    "legal_name": "Elbe Spedition GmbH",
                    "roles": ["freight_forwarder", "customs_broker"],
                    "country": "DE",
                    "email_domains": ["elbespedition-synth.example"],
                },
                ("Jana Wolf", "jana@elbespedition-synth.example"),
            )
            carrier = await self._party(
                api,
                {"legal_name": "Hapag-Lloyd AG", "roles": ["shipping_line"], "country": "DE"},
                None,
            )
            product = await api.post(
                "products",
                {
                    "sku": "IMP-ACE-995",
                    "name": "Acetone 99.5% technical grade (imported)",
                    "category": "chemicals",
                    "hs_code": "291411",
                    "hs_country": "DE",
                    "unit": "KGM",
                    "is_dg": True,
                    "origin_country": "IN",
                    "attributes": {"un_number": "UN1090", "imdg_class": "3"},
                },
            )
            for days, stage in ((-12, "at_sea"), (9, "booking")):
                await self._import(api, supplier, forwarder, carrier, product["id"], days, stage)
                report.bump("shipments")
            report.bump("parties", 3)
            report.bump("products")
        finally:
            await api.http.aclose()
        async with tenant_session(ctx, self.w.sessions) as s:
            await EventRepository(s).append(
                ctx,
                type=SEEDED_EVENT,
                subject_type="tenant",
                subject_id=tenant_id,
                payload={"counts": dict(report.counts)},
            )
        return report

    @staticmethod
    async def _party(api: Any, body: dict[str, Any], contact: tuple[str, str] | None) -> str:
        existing = await api.get("parties", q=body["legal_name"], limit=5)
        if existing["items"]:
            return str(existing["items"][0]["id"])
        party = await api.post("parties", body)
        if contact is not None:
            await api.post(
                f"parties/{party['id']}/contacts",
                {"name": contact[0], "email": contact[1], "is_primary": True},
            )
        return str(party["id"])

    async def _import(
        self,
        api: Any,
        supplier: str,
        forwarder: str,
        carrier: str,
        product_id: str,
        etd_days: int,
        stage: str,
    ) -> None:
        etd = self.now + timedelta(days=etd_days)
        eta = etd + timedelta(days=24)
        shipment = await api.post(
            "shipments",
            {
                "trade_direction": "import",
                "customer_id": supplier,
                "shipper_id": supplier,
                "origin_country": "IN",
                "destination_country": "DE",
                "pol": "INMUN",
                "pod": "DEHAM",
                "incoterm": "FOB",
                "incoterm_place": "Mundra",
                "payment_method": "open_account",
                "etd": _iso(etd),
                "eta": _iso(eta),
            },
        )
        sid = shipment["id"]
        await api.post(
            f"shipments/{sid}/lines",
            {
                "product_id": product_id,
                "description": "Acetone 99.5% technical grade, 160 kg drums",
                "hs_code": "291411",
                "quantity": "16000",
                "quantity_unit": "KGM",
                "packages_count": 100,
                "package_type": "DR",
                "net_weight": "16000",
                "gross_weight": "17200",
                "weight_unit": "KGM",
                "value_amount": "16800.00",
                "value_currency": "EUR",
            },
        )
        await api.post(f"shipments/{sid}/transitions", {"to": "booking"})
        await api.post(
            f"shipments/{sid}/bookings",
            {
                "carrier_id": carrier,
                "forwarder_id": forwarder,
                "booking_number": f"HLX{abs(etd_days)}{uuid.uuid5(uuid.NAMESPACE_DNS, sid).hex[:5].upper()}",
                "vessel_name": "SYN HAMBURG EXPRESS",
                "voyage_no": "214W",
                "etd": _iso(etd),
                "eta": _iso(eta),
                "status": "confirmed",
            },
        )
        if stage == "booking":
            return
        await api.post(f"shipments/{sid}/transitions", {"to": "docs"})
        reqs = await api.get(f"shipments/{sid}/requirements")
        for code in reqs["outstanding_for_customs"]:
            await api.post(
                f"shipments/{sid}/requirements/{code}/waive",
                {"reason": "Synthetic demo: handled by the supplier's broker"},
            )
        await api.post(f"shipments/{sid}/transitions", {"to": "customs"})
        for code, at in (("CUSTOMS_CLEARED", etd - timedelta(days=1)), ("SAILED", etd)):
            await api.post(
                f"shipments/{sid}/milestones",
                {"code": code, "actual_at": _iso(at)},
                expect=(200, 201),
            )
        await api.post(f"shipments/{sid}/transitions", {"to": "at_sea"})
