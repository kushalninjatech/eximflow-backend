"""The refund and incentive tracker beyond India (ADR 0126), end to end per pack: US duty
drawback, China's export VAT rebate, EU inward processing and Mexico's IMMEX (reliefs), India's
IGST refund and RoDTEP. Claim types, deadlines computed from the pack's claim windows (or entered
by a person), blockers, the claim lifecycle to credited / discharged, the "due before" filter, and
the relief-ledger hook. Nothing is filed for the tenant."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.payments import IncentiveUpdate
from app.services.incentive_service import IncentiveService
from app.services.relief_ledger import ReliefEntry
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    NOW,
    customer,
    if_match,
    ok,
    post,
    shipment,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _shipment(
    client: httpx.AsyncClient, ws: Workspace, *, direction: str = "export", dest: str = "DE"
) -> str:
    cust = await customer(client, ws)
    made = await shipment(
        client, ws, cust, None, trade_direction=direction, destination_country=dest
    )
    return str(made["id"])


async def _patch(
    client: httpx.AsyncClient, ws: Workspace, claim: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    r = await client.patch(
        f"{INCENTIVES}/{claim['id']}", json=body, headers=if_match(ws.headers(), claim["version"])
    )
    return ok(r)


async def _refused(
    client: httpx.AsyncClient, ws: Workspace, claim: dict[str, Any], body: dict[str, Any]
) -> tuple[int, str]:
    r = await client.patch(
        f"{INCENTIVES}/{claim['id']}", json=body, headers=if_match(ws.headers(), claim["version"])
    )
    return r.status_code, r.json().get("details", {}).get("code", "")


# ------------------------------------------------------------------ US duty drawback


async def test_us_drawback_lifecycle(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    ship = await _shipment(client, us, dest="MX")
    base = {"shipment_id": ship, "programme_code": "drawback"}

    r = await client.post(INCENTIVES, json={**base, "claim_type": "unused"}, headers=us.headers())
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "claim_type_unknown"
    assert "UNUSED_DIRECT" in r.json()["detail"]

    claim = await post(client, INCENTIVES, base, us.headers())
    assert claim["programme_kind"] == "drawback"
    assert claim["status"] == "blocked"
    assert [b["code"] for b in claim["blockers"]] == [
        "claim_type_missing",
        "declaration_missing",
        "import_entry_missing",
        "import_date_missing",
    ]
    assert claim["claim_deadline"] is None
    assert claim["deadline_source"] is None
    assert claim["declaration_fields"] == ["import_entry", "import_date"]

    claim = await _patch(
        client,
        us,
        claim,
        {
            "claim_type": "unused_direct",
            "declaration_ref": "X20261120123456",
            "declaration_date": "2026-11-20",
            "declaration_data": {
                "import_entry": "ABC-1234567-8 / 001",
                "import_date": "2024-03-15",
            },
            "currency": "USD",
            "expected_amount": "4950.00",
        },
    )
    assert claim["status"] == "eligible"
    assert claim["blockers"] == []
    assert claim["claim_type"] == "UNUSED_DIRECT"
    assert claim["claim_type_name"] == "Unused merchandise, direct identification"
    # Five years from the import of the designated merchandise (19 USC 1313(r)(1)).
    assert claim["claim_deadline"] == "2029-03-15"
    assert claim["deadline_source"] == "pack"
    assert "1313(r)(1)" in claim["deadline_basis"]
    assert claim["deadline_verified"] is True

    # A person may set the deadline (an earlier internal target); null hands it back.
    claim = await _patch(client, us, claim, {"claim_deadline": "2027-06-30"})
    assert (claim["claim_deadline"], claim["deadline_source"]) == ("2027-06-30", "person")
    assert claim["deadline_basis"] is None
    claim = await _patch(
        client,
        us,
        claim,
        {"declaration_data": {"import_entry": "ABC-1", "import_date": "2023-01-10"}},
    )
    assert claim["claim_deadline"] == "2027-06-30"  # a person's date isn't recomputed
    claim = await _patch(client, us, claim, {"claim_deadline": None})
    assert (claim["claim_deadline"], claim["deadline_source"]) == ("2028-01-10", "pack")

    due = ok(
        await client.get(INCENTIVES, params={"due_before": "2028-01-31"}, headers=us.headers())
    )
    assert [c["id"] for c in due["items"]] == [claim["id"]]
    later = ok(
        await client.get(INCENTIVES, params={"due_before": "2027-12-31"}, headers=us.headers())
    )
    assert later["items"] == []

    claim = await _patch(client, us, claim, {"status": "claimed", "claimed_amount": "4950.00"})
    claim = await _patch(client, us, claim, {"status": "sanctioned"})
    assert await _refused(client, us, claim, {"status": "received"}) == (
        422,
        "credit_amount_required",
    )
    claim = await _patch(client, us, claim, {"status": "received", "received_amount": "4900.50"})
    assert (claim["status"], claim["status_label"]) == ("received", "Received")


async def test_us_unused_merchandise_exported_too_late_is_blocked(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    ship = await _shipment(client, us, dest="CA")
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "DRAWBACK",
            "claim_type": "REJECTED",
            "declaration_ref": "X20261101000001",
            "declaration_date": "2026-11-01",
            "declaration_data": {
                "import_entry": "ABC-7654321-0 / 003",
                "import_date": "2021-06-30",
            },
        },
        us.headers(),
    )
    # Exported too late, and the 5-year claim window closed on 30 June 2026 (abandoned).
    assert [b["code"] for b in claim["blockers"]] == [
        "exported_after_window",
        "claim_window_closed",
    ]
    assert claim["claim_deadline"] == "2026-06-30"
    assert "2026-06-30" in claim["blockers"][1]["message"]
    claim = await _patch(client, us, claim, {"status": "expired"})
    assert claim["status"] == "expired"


# ------------------------------------------------------------------ China export VAT rebate


async def test_cn_vat_rebate_lifecycle(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    cn = await make_workspace(country="CN", currency="CNY", fiscal_year_start_month=1)
    ship = await _shipment(client, cn, dest="DE")
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "VAT_REBATE",
            "claim_type": "EXEMPT_REFUND",
            "declaration_ref": "531620261000123456",
            "declaration_date": "2026-11-20",
            "currency": "CNY",
            "expected_amount": "11700.00",
        },
        cn.headers(),
    )
    assert claim["programme_kind"] == "refund"
    assert claim["status"] == "eligible"
    assert claim["claim_deadline"] == "2027-04-30"
    assert claim["deadline_verified"] is True
    assert "2026 No. 11" in claim["deadline_basis"]

    # An export before the VAT Law falls under the earlier rules, still to confirm.
    claim = await _patch(client, cn, claim, {"declaration_date": "2025-12-20"})
    assert claim["claim_deadline"] == "2026-04-30"
    assert claim["deadline_verified"] is False

    claim = await _patch(client, cn, claim, {"declaration_date": "2026-11-20", "status": "claimed"})
    claim = await _patch(client, cn, claim, {"status": "received", "received_amount": "11700.00"})
    assert claim["status"] == "received"
    assert claim["claim_deadline"] == "2027-04-30"


# ------------------------------------------------------------------ EU inward processing (relief)


async def test_eu_inward_processing_is_tracked_as_a_relief(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    ship = await _shipment(client, de, direction="import", dest="DE")
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "INWARD_PROCESSING",
            "declaration_ref": "26DE123456789012A1",
            "declaration_date": "2026-11-10",
        },
        de.headers(),
    )
    assert claim["pack_code"] == "EU"
    assert claim["programme_kind"] == "relief"
    assert [b["code"] for b in claim["blockers"]] == ["authorisation_missing"]
    assert claim["status_label"] == "Blocked"
    # The period for discharge is set in each authorisation: no pack deadline.
    assert (claim["claim_deadline"], claim["deadline_source"]) == (None, None)

    claim = await _patch(
        client,
        de,
        claim,
        {
            "declaration_data": {"authorisation_ref": "IPO-DE-2026-0042"},
            "claim_deadline": "2027-05-10",
        },
    )
    assert claim["status"] == "eligible"
    assert claim["status_label"] == "Open"
    assert (claim["claim_deadline"], claim["deadline_source"]) == ("2027-05-10", "person")

    claim = await _patch(client, de, claim, {"status": "claimed"})
    assert claim["status_label"] == "Discharge filed"
    # A relief is discharged, with no credit to record.
    claim = await _patch(client, de, claim, {"status": "received"})
    assert (claim["status"], claim["status_label"]) == ("received", "Discharged")
    assert claim["received_amount"] is None


# ------------------------------------------------------------------ Mexico IMMEX (relief)


async def test_mx_immex_stay_follows_the_claim_type(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    mx = await make_workspace(country="MX", currency="MXN", fiscal_year_start_month=1)
    ship = await _shipment(client, mx, direction="import", dest="MX")
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "IMMEX",
            "claim_type": "INPUTS",
            "declaration_ref": "26 47 3420 6001234",
            "declaration_date": "2026-05-02",
            "declaration_data": {"authorisation_ref": "IMMEX-2026-001"},
        },
        mx.headers(),
    )
    assert claim["status"] == "eligible"
    assert claim["claim_deadline"] == "2027-11-02"  # 18 months (Ley Aduanera art. 108-I)
    claim = await _patch(client, mx, claim, {"claim_type": "CONTAINERS"})
    assert claim["claim_deadline"] == "2028-05-02"
    claim = await _patch(client, mx, claim, {"claim_type": "MACHINERY"})
    assert (claim["claim_deadline"], claim["deadline_source"]) == (None, None)
    claim = await _patch(client, mx, claim, {"status": "received"})
    assert claim["status_label"] == "Discharged"


# ------------------------------------------------------------------ India


async def test_in_igst_refund_deadline_and_rodtep_scheme_end(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ship = await _shipment(client, ws)
    igst = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "IGST_REFUND",
            "declaration_ref": "SB-2468101",
            "declaration_date": "2026-11-20",
            "declaration_data": {"egm_filed": True},
        },
        ws.headers(),
    )
    assert igst["programme_kind"] == "refund"
    # Two years from departure; without the sailing date, from the shipping bill date.
    assert (igst["claim_deadline"], igst["deadline_source"]) == ("2028-11-20", "pack")

    rodtep = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "RODTEP",
            "declaration_ref": "SB-2468101",
            "declaration_date": "2027-01-04",
            "declaration_data": {"rodtep_claimed": True},
        },
        ws.headers(),
    )
    assert [b["code"] for b in rodtep["blockers"]] == ["programme_not_in_force"]
    assert rodtep["claim_deadline"] is None  # the shipping bill is the claim: no window


async def test_in_advance_authorisation_is_discharged_without_an_amount(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ship = await _shipment(client, ws)
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship,
            "programme_code": "ADVANCE_AUTHORISATION",
            "declaration_ref": "SB-1357911",
            "declaration_date": "2026-11-20",
        },
        ws.headers(),
    )
    assert claim["programme_kind"] == "relief"
    claim = await _patch(client, ws, claim, {"status": "received"})
    assert claim["status_label"] == "Discharged"


# ------------------------------------------------------------------ the relief-ledger hook


class RecordingLedger:
    def __init__(self) -> None:
        self.entries: list[ReliefEntry] = []

    async def entry_changed(self, entry: ReliefEntry) -> None:
        self.entries.append(entry)


async def test_relief_claims_reach_the_ledger_hook(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    mx = await make_workspace(country="MX", currency="MXN", fiscal_year_start_month=1)
    ship = await _shipment(client, mx, direction="import", dest="MX")
    drawback_ship = await _shipment(client, mx, dest="US")
    claim = await post(
        client,
        INCENTIVES,
        {"shipment_id": ship, "programme_code": "IMMEX", "claim_type": "INPUTS"},
        mx.headers(),
    )
    drawback = await post(
        client,
        INCENTIVES,
        {"shipment_id": drawback_ship, "programme_code": "DRAWBACK"},
        mx.headers(),
    )
    ledger = RecordingLedger()
    ctx = TenantContext(tenant_id=mx.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, mx.sessions) as s:
        service = IncentiveService(
            ctx,
            PaymentRepositories.on(s),
            PaymentLookups.on(s),
            None,
            amounts_visible=True,
            relief_ledger=ledger,
        )
        await service.update(
            uuid.UUID(claim["id"]),
            IncentiveUpdate(
                declaration_ref="26 47 3420 6009999",
                declaration_date=date(2026, 6, 1),
                declaration_data={"authorisation_ref": "IMMEX-2026-002"},
            ),
            expected_version=claim["version"],
        )
        await service.update(
            uuid.UUID(drawback["id"]), IncentiveUpdate(notes="Not a relief"), expected_version=1
        )
    (entry,) = ledger.entries
    assert str(entry.claim_id) == claim["id"]
    assert (entry.pack_code, entry.programme_code, entry.claim_type) == ("MX", "IMMEX", "INPUTS")
    assert entry.authorisation_ref == "IMMEX-2026-002"
    assert entry.status == "eligible"
    assert entry.deadline is not None
    assert entry.deadline.isoformat() == "2027-12-01"


# ------------------------------------------------------------------ the packs as SET-11 shows them


async def test_pack_detail_shows_programmes_and_depths(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    us = ok(await client.get(f"{API}/country-packs/US", headers=ws.headers()))
    drawback = next(p for p in us["programmes"] if p["code"] == "DRAWBACK")
    assert drawback["kind"] == "drawback"
    assert len(drawback["claim_types"]) == 6
    (window,) = drawback["windows"]
    assert (window["anchor"], window["months"], window["verified"]) == ("import_date", 60, True)
    assert window["lapses"] is True
    assert drawback["steps"][0]["by"] == "you"
    assert any("190.72" in r for r in drawback["records"])
    assert {p["key"] for p in us["parameters_list"]} >= {"drawback_refund_share"}
    depth = {c["key"]: c["depth"] for c in us["capabilities"]}
    assert depth["incentives"] == "deep"

    cn = ok(await client.get(f"{API}/country-packs/CN", headers=ws.headers()))
    rebate = next(p for p in cn["programmes"] if p["code"] == "VAT_REBATE")
    assert [w["next_year_by"] for w in rebate["windows"]] == ["04-30", "04-30"]
    assert [w["current"] for w in rebate["windows"]] == [True, False]

    de = ok(await client.get(f"{API}/country-packs/DE", headers=ws.headers()))
    ip = next(p for p in de["programmes"] if p["code"] == "INWARD_PROCESSING")
    assert ip["kind"] == "relief"
    assert ip["relief"]["authorisation_fact"] == "authorisation_ref"
    assert "30 days" in ip["relief"]["closing"]

    india = ok(await client.get(f"{API}/country-packs/IN", headers=ws.headers()))
    rosctl = next(p for p in india["programmes"] if p["code"] == "ROSCTL")
    assert rosctl["verified"] is False
    assert rosctl["verify"]
    assert rosctl["in_force"] is True

    listed = ok(await client.get(f"{API}/country-packs", headers=ws.headers()))
    for item in listed["items"]:
        keys = [c["key"] for c in item["capabilities"]]
        assert keys == [
            "tax_ids",
            "tariff",
            "customs",
            "incentives",
            "realisation",
            "registrations",
            "record_retention",
        ]
        assert all(
            c["depth"] in {"deep", "standard", "basic", "none"} for c in item["capabilities"]
        )
