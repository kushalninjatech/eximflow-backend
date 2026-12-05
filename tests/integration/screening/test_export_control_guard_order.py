"""The confirm guards' order on a sales order (#500, #116 ADR 0284): sanctions screening answers
before export controls, and neither opens a credit hold while it refuses; only once both pass does
the credit check run. All data is synthetic."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core import clock
from app.packs.registry import list_packs
from app.services.screening.ingestion import ScreeningListIngestion
from tests.integration.conftest import Workspace
from tests.integration.export_controls.test_checks import (
    NLR,
    SO,
    classify,
    code,
    confirm,
    decide,
    lookup,
    order,
    product,
    status,
)
from tests.integration.screening.conftest import API, load, ok
from tests.integration.screening.test_holds_and_isolation import (
    HELD_NAME,
    clear,
    pending_match,
    rename,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def regimes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The synthetic EAR regime in the IN pack, as `test_checks.py` sets it up."""
    monkeypatch.setattr("app.services.export_controls.get_pack", lookup)
    monkeypatch.setattr(
        "app.services.export_controls.list_packs",
        lambda: tuple(lookup(p.code) for p in list_packs()),
    )
    monkeypatch.setattr("app.services.export_controls.evaluation.get_pack", lookup)


async def credit_hold(client: httpx.AsyncClient, ws: Workspace, so_id: str) -> object:
    current = ok(await client.get(f"{SO}/{so_id}", headers=ws.headers()))
    assert current["status"] != "confirmed"
    return current["credit_hold"]


async def test_sanctions_answer_before_export_controls_and_neither_opens_a_credit_hold(
    client: httpx.AsyncClient,
    ws: Workspace,
    ingestion: ScreeningListIngestion,
    regimes: None,
) -> None:
    # A buyer over its credit limit (USD 10 for a USD 20,000 order).
    buyer = ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": f"Synthetic Gulf Telecom {uuid.uuid4().hex[:6]}",
                "roles": ["customer"],
                "country": "AE",
                "credit_limit_amount": "10",
                "credit_limit_currency": "USD",
            },
            headers=ws.headers(),
        ),
        201,
    )
    ok(
        await client.post(
            f"{API}/fx-rates",
            json={
                "base": "USD",
                "quote": "INR",
                "rate": "80.0000",
                "rate_date": clock.now().date().isoformat(),
            },
            headers=ws.headers(),
        ),
        201,
    )
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, buyer["id"], pid)
    assert [ln["status"] for ln in (await status(client, ws, so))["lines"]] == ["needs_decision"]
    # The buyer turns out to be named like a listed company: a pending sanctions match.
    await load(ingestion)
    await rename(client, ws, buyer["id"], HELD_NAME)
    match = await pending_match(client, ws, buyer["id"])

    # Both guards would refuse: sanctions answers first, and no credit hold is opened.
    first = await confirm(client, ws, so)
    assert (first.status_code, code(first)) == (409, "screening_unresolved"), first.text
    assert await credit_hold(client, ws, so["id"]) is None

    # The match cleared: export controls answer, still no credit hold.
    await clear(client, ws, match)
    second = await confirm(client, ws, so)
    assert (second.status_code, code(second)) == (409, "export_control_unresolved"), second.text
    assert await credit_hold(client, ws, so["id"]) is None

    # The line decided (no licence needed, with a reason): the credit check runs and holds.
    ok(await decide(client, ws, so, NLR))
    held = await confirm(client, ws, so)
    assert held.status_code == 202, held.text
    assert held.json()["credit_hold"]["status"] == "pending"
