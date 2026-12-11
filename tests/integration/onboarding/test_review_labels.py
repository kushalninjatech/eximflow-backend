"""Onboarding review labels (#1044): `duplicate_of.label` and `created_record.label` carry the
record's display name on every read, never another workspace's record, and are loaded in one
query per page. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.onboarding_constants import ProposalKind
from tests.integration.conftest import Workspace
from tests.integration.onboarding.test_review_accept_kinds import accept
from tests.integration.onboarding.test_review_api import (
    API,
    BANK,
    PARTY,
    PRODUCT,
    add_proposal,
    make_batch,
)

SERIES = {"key": "invoice", "template": "EXP/{fy}/{seq:4}", "next_value": "119"}
REGISTRATION = {"type_code": "IEC", "number": "0388000001"}


@contextmanager
def counting(engine: AsyncEngine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def _party(client: httpx.AsyncClient, ws: Workspace, name: str) -> uuid.UUID:
    r = await client.post(
        "/api/v1/parties",
        json={"legal_name": name, "country": "DE", "roles": ["customer"]},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


async def _created(
    client: httpx.AsyncClient, ws: Workspace, batch_id: uuid.UUID, kind: ProposalKind, values: Any
) -> dict[str, Any]:
    pid = await add_proposal(ws, batch_id, kind, values)
    r = await accept(client, ws, batch_id, pid)
    assert r.status_code == 200, r.text
    record: dict[str, Any] = r.json()["created_record"]
    return record


async def _get(
    client: httpx.AsyncClient, ws: Workspace, batch_id: uuid.UUID, pid: uuid.UUID
) -> Any:
    r = await client.get(f"{API}/{batch_id}/proposals/{pid}", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- AC1 duplicate labels by kind


async def test_duplicate_of_label_for_every_kind(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch_id, _ = await make_batch(ws, files=())
    party_id = await _party(client, ws, PARTY["legal_name"])
    product = await client.post(
        "/api/v1/products",
        json={"sku": "SYN-EXISTING", "name": PRODUCT["name"], "unit": "KGM"},
        headers=ws.headers(),
    )
    assert product.status_code == 201, product.text
    product_id = uuid.UUID(product.json()["id"])
    # The other kinds' existing records are created through review itself.
    reg = await _created(client, ws, batch_id, ProposalKind.COMPANY_REGISTRATION, REGISTRATION)
    bank = await _created(client, ws, batch_id, ProposalKind.COMPANY_BANK_ACCOUNT, BANK)
    series = await _created(client, ws, batch_id, ProposalKind.NUMBERING_SERIES, SERIES)

    expected = {
        ProposalKind.PARTY: ("party", party_id, PARTY["legal_name"]),
        ProposalKind.PRODUCT: ("product", product_id, PRODUCT["name"]),
        ProposalKind.COMPANY_REGISTRATION: (reg["type"], uuid.UUID(reg["id"]), "IEC 0388000001"),
        ProposalKind.COMPANY_BANK_ACCOUNT: (bank["type"], uuid.UUID(bank["id"]), BANK["label"]),
        ProposalKind.NUMBERING_SERIES: (series["type"], uuid.UUID(series["id"]), "invoice"),
    }
    pids: dict[uuid.UUID, str] = {}
    for kind, (record_type, record_id, label) in expected.items():
        values = {"key": "invoice"} if kind is ProposalKind.NUMBERING_SERIES else {"x": "y"}
        pid = await add_proposal(ws, batch_id, kind, values, duplicate_of=(record_type, record_id))
        pids[pid] = label
        # One proposal read.
        assert (await _get(client, ws, batch_id, pid))["duplicate_of"] == {
            "type": record_type,
            "id": str(record_id),
            "label": label,
        }

    # The list carries the same labels.
    r = await client.get(
        f"{API}/{batch_id}/proposals", params={"duplicates": True}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    listed = {uuid.UUID(i["id"]): i["duplicate_of"]["label"] for i in r.json()["items"]}
    assert listed == pids


# ---------------------------------------------------------------- AC2 created record label


async def test_created_record_label_on_later_reads(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    batch_id, _ = await make_batch(ws, files=())
    pid = await add_proposal(ws, batch_id, ProposalKind.PRODUCT, PRODUCT)
    r = await accept(client, ws, batch_id, pid)
    assert r.status_code == 200, r.text
    record = r.json()["created_record"]
    assert record["label"] == PRODUCT["name"]

    later = await _get(client, ws, batch_id, pid)
    assert later["created_record"] == record
    listed = (await client.get(f"{API}/{batch_id}/proposals", headers=ws.headers())).json()
    assert [i["created_record"] for i in listed["items"]] == [record]

    # A linked proposal names the record it links to as well.
    party_id = await _party(client, ws, "Linked Synthetic GmbH")
    linked = await add_proposal(
        ws,
        batch_id,
        ProposalKind.PARTY,
        {**PARTY, "legal_name": "Linked Synthetic GmbH"},
        duplicate_of=("party", party_id),
    )
    assert (await accept(client, ws, batch_id, linked)).status_code == 200
    body = await _get(client, ws, batch_id, linked)
    assert body["status"] == "linked"
    assert body["created_record"] == {
        "type": "party",
        "id": str(party_id),
        "label": "Linked Synthetic GmbH",
    }


# ---------------------------------------------------------------- AC3 other tenant, gone record


async def test_other_tenant_and_gone_records_have_no_label(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    theirs = await _party(client, other_ws, "Other Tenant Synthetic AG")
    batch_id, _ = await make_batch(ws, files=())
    foreign = await add_proposal(
        ws, batch_id, ProposalKind.PARTY, PARTY, duplicate_of=("party", theirs)
    )
    gone = await add_proposal(
        ws, batch_id, ProposalKind.PRODUCT, PRODUCT, duplicate_of=("product", uuid.uuid4())
    )
    unknown_type = await add_proposal(
        ws, batch_id, ProposalKind.PARTY, PARTY, duplicate_of=("spaceship", uuid.uuid4())
    )
    for pid in (foreign, gone, unknown_type):
        body = await _get(client, ws, batch_id, pid)
        assert body["duplicate_of"]["label"] is None
    r = await client.get(f"{API}/{batch_id}/proposals", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert [i["duplicate_of"]["label"] for i in r.json()["items"]] == [None, None, None]
    assert "Other Tenant Synthetic AG" not in r.text


# ---------------------------------------------------------------- AC4 one query per page


async def test_labels_are_one_query_per_page(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    batch_id, _ = await make_batch(ws, files=())
    url = f"{API}/{batch_id}/proposals"

    async def seed(n: int) -> None:
        for i in range(n):
            party_id = await _party(client, ws, f"Count Synthetic {uuid.uuid4().hex[:8]} {i}")
            await add_proposal(
                ws, batch_id, ProposalKind.PARTY, PARTY, duplicate_of=("party", party_id)
            )
            await add_proposal(
                ws, batch_id, ProposalKind.PRODUCT, PRODUCT, duplicate_of=("product", uuid.uuid4())
            )

    await seed(2)
    with counting(api_engine) as few:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert all(i["duplicate_of"] for i in r.json()["items"])
    await seed(8)
    with counting(api_engine) as many:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 20
    assert len(many) == len(few), "\n".join(many)
    # Parties and products are named by one statement.
    label_queries = [s for s in many if "parties" in s and "products" in s]
    assert len(label_queries) == 1, "\n".join(many)
