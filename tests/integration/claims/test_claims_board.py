"""The claims board (ADR 0378 §5, CLM-01): `GET /claims?group_by=` groups in workflow order with
counts and claimed totals per currency (EUR and USD never summed together), honours the list's
filters, caps the items per group without changing the counts, and leaves hidden amounts out of
the totals. Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.claims.support import CLAIMS, create, filed, walk
from tests.integration.conftest import Workspace
from tests.integration.payments.support import NOW, ok


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def money(amount: str, currency: str) -> dict[str, str]:
    return {"amount": amount, "currency": currency}


async def _seed(client: httpx.AsyncClient, ws: Workspace) -> dict[str, dict[str, Any]]:
    """Draft: USD 4,800 + USD 200.50 + EUR 1,500 (received); lodged: USD 900 (received);
    negotiating: USD 4,800 filed with a carrier."""
    out = {
        "usd": await create(client, ws),
        "usd_small": await create(client, ws, claimed=money("200.50", "USD"), kind="quantity"),
        "eur": await create(client, ws, claimed=money("1500", "EUR")),
        "lodged": await walk(
            client, ws, await create(client, ws, claimed=money("900", "USD")), ["lodged"]
        ),
    }
    theirs = ok(await client.post(CLAIMS, json=filed(), headers=ws.headers()), 201)
    out["filed"] = await walk(client, ws, theirs, ["lodged", "negotiating"])
    return out


async def board(
    client: httpx.AsyncClient, ws: Workspace, query: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    return ok(await client.get(f"{CLAIMS}?{query}", headers=headers or ws.headers()))


async def test_ac4_group_by_status_in_workflow_order_with_totals_per_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _seed(client, ws)
    got = await board(client, ws, "group_by=status")
    assert got["total"] == 5
    assert [(g["key"], g["label"], g["count"]) for g in got["groups"]] == [
        ("draft", "Draft", 3),
        ("lodged", "Lodged", 1),
        ("negotiating", "Negotiating", 1),
    ]
    draft, lodged, negotiating = got["groups"]
    # EUR and USD claims are never summed together.
    assert draft["totals"] == [money("1500.0000", "EUR"), money("5000.5000", "USD")]
    assert lodged["totals"] == [money("900.0000", "USD")]
    assert negotiating["totals"] == [money("4800.0000", "USD")]
    assert [c["id"] for c in draft["items"]] == [
        made["eur"]["id"],
        made["usd_small"]["id"],
        made["usd"]["id"],
    ]
    assert [c["id"] for c in negotiating["items"]] == [made["filed"]["id"]]
    assert all(c["status"] == "draft" for c in draft["items"])


async def test_ac4_group_by_kind_and_direction(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _seed(client, ws)
    by_kind = await board(client, ws, "group_by=kind")
    assert [(g["key"], g["count"]) for g in by_kind["groups"]] == [
        ("quality", 3),
        ("quantity", 1),
        ("transit_damage", 1),
    ]
    assert by_kind["groups"][0]["totals"] == [
        money("1500.0000", "EUR"),
        money("5700.0000", "USD"),
    ]
    by_direction = await board(client, ws, "group_by=direction")
    assert [(g["key"], g["label"], g["count"]) for g in by_direction["groups"]] == [
        ("received", "Received", 4),
        ("filed", "Filed", 1),
    ]


async def test_ac4_board_honours_filters_and_caps_items_not_counts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _seed(client, ws)
    only_filed = await board(client, ws, "group_by=status&direction=filed")
    assert [(g["key"], g["count"]) for g in only_filed["groups"]] == [("negotiating", 1)]
    usd = await board(client, ws, "group_by=status&q=moisture&status=draft")
    assert [(g["key"], g["count"]) for g in usd["groups"]] == [("draft", 3)]
    capped = await board(client, ws, "group_by=status&limit=1")
    draft = capped["groups"][0]
    assert (draft["count"], len(draft["items"])) == (3, 1)
    assert draft["totals"] == [money("1500.0000", "EUR"), money("5000.5000", "USD")]
    empty = await board(client, ws, "group_by=status&kind=other")
    assert empty == {"groups": [], "total": 0}


async def test_ac7_board_totals_leave_out_amounts_the_reader_may_not_see(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _seed(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    got = await board(client, ws, "group_by=status", viewer)
    draft, lodged, negotiating = got["groups"]
    # Counts stay; received amounts are hidden, filed ones are not.
    assert (draft["count"], draft["totals"]) == (3, [])
    assert (lodged["count"], lodged["totals"]) == (1, [])
    assert negotiating["totals"] == [money("4800.0000", "USD")]
    assert all(c["claimed"] is None for c in draft["items"])
    assert all(c["amounts_visible"] is False for c in draft["items"])
