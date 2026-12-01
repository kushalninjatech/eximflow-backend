"""Synthetic load data (M12): 500 tenants, 50k shipments, 2M messages at --scale 1.

    uv run python -m loadtests.generate --scale 0.02     # 10 tenants, 1k shipments, 40k messages

Every tenant gets the same shape as a busy real workspace: 100 shipments, 20 customers, 50
products and 400 threads of 10 messages (spread over six months). `--scale` changes the number of
tenants, not their size, so per-tenant query plans match production. Writes go through the app
role inside each tenant's RLS transaction, in bulk. All data is synthetic (hard rule 10).

The tenants' sign-in tokens (fake auth: development only) are written to loadtests/.tenants.json
for the Locust scenarios.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import insert

from app.core import clock
from app.core.constants import ActorType
from app.core.integration_constants import (
    IntegrationProvider,
    LinkStatus,
    MessageDirection,
    ThreadChannel,
)
from app.core.shipment_constants import (
    DocumentsState,
    IncotermCode,
    MoneyState,
    OpsState,
    PaymentMethod,
    RegulatoryState,
    ShipmentStatus,
)
from app.core.shipment_status import TrackSnapshot, phase_of
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.message import Message, MessageThread
from app.models.party import Party
from app.models.product import Product
from app.models.shipment import Shipment
from app.schemas.auth import TenantProvision
from app.services.provisioning_service import ProvisioningService

FULL = {"tenants": 500, "shipments": 50_000, "messages": 2_000_000}
PER_TENANT = {"customers": 20, "products": 50, "shipments": 100, "threads": 400, "messages": 10}
LANES = [
    ("INNSA", "DEHAM", "DE"),
    ("INMUN", "BEANR", "BE"),
    ("INNSA", "AEJEA", "AE"),
    ("INMAA", "KRPUS", "KR"),
    ("INNSA", "USSAV", "US"),
    ("INMUN", "NLRTM", "NL"),
]
# Open export shipments spread across the board (ADR 0071): (ops, documents, money, regulatory).
# Indian exporters realise their proceeds (ADR 0045), so `paid` isn't the end of money.
_O, _D, _M, _R = OpsState, DocumentsState, MoneyState, RegulatoryState
TRACKS = [
    TrackSnapshot(
        status=ShipmentStatus.OPEN,
        ops=ops,
        documents=documents,
        money=money,
        regulatory=regulatory,
        realisation_required=True,
    )
    for ops, documents, money, regulatory in (
        (_O.PLANNING, _D.NOT_STARTED, _M.NOT_INVOICED, _R.NOT_STARTED),
        (_O.BOOKED, _D.NOT_STARTED, _M.NOT_INVOICED, _R.NOT_STARTED),
        (_O.BOOKED, _D.IN_PROGRESS, _M.INVOICED, _R.NOT_STARTED),
        (_O.GATED_IN, _D.APPROVED, _M.INVOICED, _R.FILED),
        (_O.SAILED, _D.APPROVED, _M.INVOICED, _R.POST_SHIPMENT),
        (_O.ARRIVED, _D.RELEASED, _M.PARTLY_PAID, _R.POST_SHIPMENT),
        (_O.DELIVERED, _D.RELEASED, _M.PAID, _R.POST_SHIPMENT),
    )
]
OUT = Path(__file__).with_name(".tenants.json")


def _track_columns(snapshot: TrackSnapshot) -> dict[str, Any]:
    return {
        "status": snapshot.status.value,
        "ops_state": snapshot.ops.value,
        "documents_state": snapshot.documents.value,
        "money_state": snapshot.money.value,
        "regulatory_state": snapshot.regulatory.value,
        "realisation_required": snapshot.realisation_required,
        "phase": phase_of(snapshot).value,
    }


async def _chunks(session: Any, model: Any, rows: list[dict[str, Any]], size: int = 1000) -> None:
    for start in range(0, len(rows), size):
        await session.execute(insert(model), rows[start : start + size])


async def seed_tenant(n: int, rng: random.Random, run: str) -> dict[str, str]:
    tag = f"{run}{n:04d}"
    org, subject = f"org_load_{tag}", f"user_load_{tag}"
    tenant_id, _ = await ProvisioningService(SessionFactory).provision(
        TenantProvision(
            name=f"Load Test Exports {tag}",
            slug=f"load-{tag}",
            country="IN",
            base_currency="INR",
            external_org_id=org,
            owner_email=f"owner-{tag}@load.example.test",
            owner_name="Load Owner",
            owner_auth_provider="fake",
            owner_auth_subject=subject,
        ),
        fiscal_year_start_month=4,
    )
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    now = clock.now()
    async with tenant_session(ctx, SessionFactory) as s:
        customers = [uuid.uuid4() for _ in range(PER_TENANT["customers"])]
        await _chunks(
            s,
            Party,
            [
                {
                    "id": c,
                    "tenant_id": tenant_id,
                    "legal_name": f"Synthetic Buyer {tag}-{i}",
                    "roles": ["customer"],
                    "country": rng.choice(LANES)[2],
                    "tax_ids": [],
                    "email_domains": [f"buyer{i}.example.test"],
                }
                for i, c in enumerate(customers)
            ],
        )
        await _chunks(
            s,
            Product,
            [
                {
                    "tenant_id": tenant_id,
                    "sku": f"SKU-{i:04d}",
                    "name": f"Synthetic goods {i}",
                    "unit": "KGM",
                }
                for i in range(PER_TENANT["products"])
            ],
        )
        shipments = []
        for i in range(PER_TENANT["shipments"]):
            pol, pod, country = rng.choice(LANES)
            etd = now + timedelta(days=rng.randint(-120, 60))
            shipments.append(
                {
                    "id": uuid.uuid4(),
                    "tenant_id": tenant_id,
                    "ref": f"EXP-{i:04d}",
                    "customer_id": rng.choice(customers),
                    "destination_country": country,
                    "origin_country": "IN",
                    "pol": pol,
                    "pod": pod,
                    "incoterm": rng.choice(list(IncotermCode)).value,
                    "payment_method": rng.choice(list(PaymentMethod)).value,
                    **_track_columns(rng.choice(TRACKS)),
                    "etd": etd,
                    "eta": etd + timedelta(days=25),
                }
            )
        await _chunks(s, Shipment, shipments)
        threads, messages = [], []
        for _ in range(PER_TENANT["threads"]):
            thread_id = uuid.uuid4()
            last = now - timedelta(minutes=rng.randint(0, 180 * 24 * 60))
            linked = rng.random() < 0.8
            threads.append(
                {
                    "id": thread_id,
                    "tenant_id": tenant_id,
                    "channel": ThreadChannel.EMAIL.value,
                    "provider": IntegrationProvider.GMAIL.value,
                    "subject": "Synthetic shipment thread",
                    "shipment_id": rng.choice(shipments)["id"] if linked else None,
                    "link_status": (
                        LinkStatus.LINKED if linked else LinkStatus.NEEDS_LINKING
                    ).value,
                    "last_message_at": last,
                }
            )
            for m in range(PER_TENANT["messages"]):
                sent = last - timedelta(hours=m * 6)
                messages.append(
                    {
                        "tenant_id": tenant_id,
                        "thread_id": thread_id,
                        "created_at": sent,
                        "channel": ThreadChannel.EMAIL.value,
                        "provider": IntegrationProvider.GMAIL.value,
                        "direction": rng.choice(list(MessageDirection)).value,
                        "provider_message_id": f"load-{uuid.uuid4().hex}",
                        "sent_at": sent,
                        "subject": "Synthetic shipment thread",
                        "preview": "Synthetic message body",
                    }
                )
        await _chunks(s, MessageThread, threads)
        await _chunks(s, Message, messages, size=2000)
    return {"tenant_id": str(tenant_id), "token": f"fake:{org}:{subject}"}


async def main(scale: float, seed: int, concurrency: int) -> None:
    tenants = max(1, round(FULL["tenants"] * scale))
    rng = random.Random(seed)
    run = uuid.uuid4().hex[:4]
    started = time.monotonic()
    sem = asyncio.Semaphore(concurrency)
    done: list[dict[str, str]] = []

    async def one(n: int) -> None:
        async with sem:
            done.append(await seed_tenant(n, random.Random(rng.random()), run))

    await asyncio.gather(*(one(n) for n in range(tenants)))
    existing = json.loads(OUT.read_text()) if OUT.exists() else []
    OUT.write_text(json.dumps(existing + done, indent=1))
    print(
        f"{tenants} tenants, {tenants * PER_TENANT['shipments']} shipments, "
        f"{tenants * PER_TENANT['threads'] * PER_TENANT['messages']} messages "
        f"in {time.monotonic() - started:.0f}s -> {OUT}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scale", type=float, default=0.02, help="1.0 = 500 tenants")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    asyncio.run(main(args.scale, args.seed, args.concurrency))
