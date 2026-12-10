"""Seed module `lc_bank` (#263): LCs and bank bills in every state, made through the API."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.seed.demo import DemoClient, DemoReport, DemoWorld
from app.seed.demo_data import DEMO_ORG, EU_ORG, USERS
from app.seed.modules.base import DemoWorkspace
from app.seed.modules.lc_bank import LCBankModule
from app.seed.modules.runner import run_modules
from app.seed.modules.workspaces import resolve_workspaces

OPS_EMAIL = next(u.email for u in USERS if u.key == "ops")


class _NoMarkers:
    """Forget what was seeded, so a second run really reruns the module."""

    async def is_seeded(self, ws: DemoWorkspace, module_key: str) -> bool:
        return False

    async def mark(self, ws: DemoWorkspace, module_key: str, created: int) -> None:
        return None


@pytest.fixture
def api(demo: list[DemoReport], demo_world: DemoWorld) -> DemoClient:
    return demo_world.client(DEMO_ORG)


async def _lcs(api: DemoClient) -> dict[str, dict[str, Any]]:
    page = await api.get("letters-of-credit", limit=200)
    return {lc["lc_number"]: lc for lc in page["items"] if lc["lc_number"].startswith("SYN/MER/")}


async def _by_kind(api: DemoClient) -> dict[str, dict[str, Any]]:
    """a (utilised), b (usance), c (amended), d (by hand, expiring)."""
    lcs = list((await _lcs(api)).values())
    detail = [await api.get(f"letters-of-credit/{lc['id']}") for lc in lcs]
    out: dict[str, dict[str, Any]] = {}
    for lc in detail:
        if lc["source"] == "manual":
            out["d"] = lc
        elif lc["status"] == "utilized":
            out["a"] = lc
        elif lc["amendment_count"] == 2:
            out["c"] = lc
        else:
            out["b"] = lc
    return out


async def test_ac1_lc_states(api: DemoClient) -> None:
    lcs = await _lcs(api)
    assert len(lcs) == 4
    kinds = await _by_kind(api)
    assert set(kinds) == {"a", "b", "c", "d"}
    assert {lc["status"] for lc in kinds.values()} == {"received", "accepted", "utilized"}
    a = await api.get(f"letters-of-credit/{kinds['a']['id']}/utilisation")
    assert a["drawn_amount"] == a["amount"]
    assert a["settled_amount"] == a["amount"]
    assert kinds["a"]["confirmation"] == "CONFIRM"
    b = await api.get(f"letters-of-credit/{kinds['b']['id']}/utilisation")
    assert 0 < float(b["utilised_pct"]) < 100
    assert kinds["d"]["days_to_expiry"] == 10
    assert (await api.get("letters-of-credit", limit=200))["items"]


async def test_ac2_amendments_scrutiny_links(api: DemoClient) -> None:
    kinds = await _by_kind(api)
    c = kinds["c"]
    amendments = await api.get(f"letters-of-credit/{c['id']}/amendments")
    assert sorted(a["status"] for a in amendments) == ["accepted", "rejected"]
    accepted = next(a for a in amendments if a["status"] == "accepted")
    assert "latest_shipment_date" in accepted["changes"]
    rejected = next(a for a in amendments if a["status"] == "rejected")
    assert "amount" in rejected["changes"]
    for key in ("b", "c"):
        lc = kinds[key]
        scrutiny = await api.get(f"letters-of-credit/{lc['id']}/scrutiny")
        assert scrutiny["version"] > 0
        assert scrutiny["complete"] is True
        assert scrutiny["summary"]["pending"] == 0
        kinds_linked = {link["subject_type"] for link in lc["links"]}
        assert kinds_linked == ({"sales_order", "shipment"} if key == "b" else {"sales_order"})


async def test_ac3_bank_submissions(api: DemoClient) -> None:
    kinds = await _by_kind(api)
    subs = (await api.get("bank-submissions", limit=200))["items"]
    mine = [
        s for s in subs if s["lc_id"] in {k["id"] for k in kinds.values()} or s["route"] == "dp"
    ]
    assert len(mine) >= 3
    b = next(s for s in mine if s["lc_id"] == kinds["b"]["id"])
    assert b["open_discrepancies"] == 1
    assert len(b["discrepancies"]) == 1
    a = next(s for s in mine if s["lc_id"] == kinds["a"]["id"])
    assert a["status"] == "settled"
    assert a["acceptance_date"]
    assert a["maturity_date"]
    collection = [s for s in mine if s["lc_id"] is None]
    assert [s["route"] for s in collection] == ["dp"]
    assert date.fromisoformat(a["maturity_date"]) > date.fromisoformat(a["acceptance_date"])


async def test_ac4_audited_through_api(api: DemoClient) -> None:
    kinds = await _by_kind(api)
    for kind in kinds.values():
        rows = (await api.get("audit", subject_type="letter_of_credit", subject_id=kind["id"]))[
            "items"
        ]
        assert rows
        assert {r["actor_type"] for r in rows} == {"human"}
        assert all(r["actor_id"] for r in rows)
    ops = next(m for m in await api.get("workspace/members") if m["email"] == OPS_EMAIL)
    subs = (await api.get("bank-submissions", limit=200))["items"]
    mine = next(s for s in subs if s["lc_id"] == kinds["b"]["id"])
    audit = await api.get("audit", subject_type="bank_submission", subject_id=mine["id"])
    created = [r for r in audit["items"] if r["action"] == "create"]
    assert created
    assert {str(r["actor_id"]) for r in created} == {str(ops["user_id"])}


async def test_ac5_idempotent_and_scoped(
    api: DemoClient, demo_world: DemoWorld, demo: list[DemoReport]
) -> None:
    before = len((await api.get("letters-of-credit", limit=200))["items"])
    workspaces = await resolve_workspaces(demo_world.sessions)
    again = await run_modules(
        demo_world, workspaces, modules=[LCBankModule], markers=_NoMarkers(), now=None
    )
    assert again == {"lc_bank": {"meridian": 0, "harbourline": 0, "gulfgate": 0}}
    assert len((await api.get("letters-of-credit", limit=200))["items"]) == before
    eu = demo_world.client(EU_ORG, "demo_eu_")
    assert (await eu.get("letters-of-credit", limit=200))["items"] == []
    assert (await eu.get("bank-submissions", limit=200))["items"] == []


SMALL = (
    ("harbourline", "org_demo_harbourline", "demo_hk_"),
    ("gulfgate", "org_demo_gulfgate", "demo_ae_"),
)


async def _story_state(api: DemoClient, tag: str) -> dict[str, Any]:
    """The a/b/c/d LCs of a small workspace with their shipments and bills."""
    lcs = [
        lc
        for lc in (await api.get("letters-of-credit", limit=200))["items"]
        if lc["lc_number"].startswith(f"SYN/{tag}/LC/")
    ]
    detail = [await api.get(f"letters-of-credit/{lc['id']}") for lc in lcs]
    subs = (await api.get("bank-submissions", limit=200))["items"]
    return {"lcs": detail, "subs": subs}


async def test_ac1_small_workspaces_one_shipment_per_story(
    demo_world: DemoWorld, demo: list[DemoReport]
) -> None:
    """#820: harbourline and gulfgate (three shipments each) still get a/b/c/d and three bills,
    with no shipment carrying two LCs or both an LC bill and a D/P bill."""
    for key, org, prefix in SMALL:
        api = demo_world.client(org, prefix)
        state = await _story_state(api, key[:3].upper())
        lcs = state["lcs"]
        assert len({lc["lc_number"] for lc in lcs}) == 4, key
        by: dict[str, Any] = dict.fromkeys("abcd")
        for lc in lcs:
            if lc["source"] == "manual":
                by["d"] = lc
            elif lc["status"] == "utilized":
                by["a"] = lc
            elif lc["amendment_count"] == 2:
                by["c"] = lc
            else:
                by["b"] = lc
        assert all(by.values()), (key, {k: bool(v) for k, v in by.items()})
        assert by["d"]["status"] == "received"
        assert {lk["subject_type"] for lk in by["d"]["links"]} <= {"sales_order"}
        assert {lk["subject_type"] for lk in by["c"]["links"]} == {"sales_order"}
        shipment_lcs: dict[str, int] = {}
        for lc in lcs:
            for link in lc["links"]:
                if link["subject_type"] == "shipment":
                    sid = str(link["subject_id"])
                    shipment_lcs[sid] = shipment_lcs.get(sid, 0) + 1
        assert all(n == 1 for n in shipment_lcs.values()), (key, shipment_lcs)
        subs = state["subs"]
        assert len(subs) >= 3, key
        dp = [s for s in subs if s["route"] == "dp"]
        lc_bills = [s for s in subs if s["route"] == "lc"]
        dp_ships = {str(x["shipment_id"]) for s in dp for x in s["shipments"]}
        lc_ships = {str(x["shipment_id"]) for s in lc_bills for x in s["shipments"]}
        assert len(dp) == 1
        assert dp_ships.isdisjoint(lc_ships), key


async def test_ac2_rerun_after_shipments_change_creates_nothing(
    demo_world: DemoWorld, demo: list[DemoReport], monkeypatch: pytest.MonkeyPatch
) -> None:
    """#820: a rerun when the open shipments differ (one gone, or the order changed) re-plans
    nothing: no new LC or bill, and each LC keeps its own bills."""
    from app.seed.modules.refs import WorkspaceRefs

    workspaces = await resolve_workspaces(demo_world.sessions)
    small = [w for w in workspaces if w.key in {"harbourline", "gulfgate"}]
    before = {}
    for key, org, prefix in SMALL:
        api = demo_world.client(org, prefix)
        state = await _story_state(api, key[:3].upper())
        before[key] = (
            {lc["lc_number"]: lc["id"] for lc in state["lcs"]},
            {s["id"]: s["lc_id"] for s in state["subs"]},
        )
    real = WorkspaceRefs.shipments

    async def shrunk(self: WorkspaceRefs) -> dict[str, dict[str, Any]]:
        rows = await real(self)
        return dict(list(rows.items())[1:])

    async def reordered(self: WorkspaceRefs) -> dict[str, dict[str, Any]]:
        rows = await real(self)
        return dict(reversed(list(rows.items())))

    for variant in (shrunk, reordered):
        monkeypatch.setattr(WorkspaceRefs, "shipments", variant)
        again = await run_modules(
            demo_world, small, modules=[LCBankModule], markers=_NoMarkers(), now=None
        )
        assert again == {"lc_bank": {"gulfgate": 0, "harbourline": 0}}, variant.__name__
    for key, org, prefix in SMALL:
        api = demo_world.client(org, prefix)
        state = await _story_state(api, key[:3].upper())
        assert {lc["lc_number"]: lc["id"] for lc in state["lcs"]} == before[key][0]
        assert {s["id"]: s["lc_id"] for s in state["subs"]} == before[key][1]


async def test_ac2_no_plan_warns(
    demo_world: DemoWorld, demo: list[DemoReport], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _none(self: LCBankModule) -> None:
        return None

    monkeypatch.setattr(LCBankModule, "_plan", _none)
    workspaces = await resolve_workspaces(demo_world.sessions)
    gulfgate = next(w for w in workspaces if w.key == "gulfgate")
    with capture_logs() as logs:
        done = await run_modules(
            demo_world, [gulfgate], modules=[LCBankModule], markers=_NoMarkers(), now=None
        )
    assert done == {"lc_bank": {"gulfgate": 0}}
    assert any(entry["event"] == "seed_lc_bank_cannot_plan" for entry in logs)
