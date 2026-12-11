"""IGST refund pre-check results as blockers on the claims (#881): an uploaded GSTR-1 that
disagrees with, or lacks, a claim's shipping bill blocks the claim; a corrected return, or a fix
on our side, clears it. Never on missing data. Synthetic data only (GSTINs from
`tests/packs/gstr1_samples.py`)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import event
from tests.integration.masters.support import member_headers
from tests.integration.payments.money_support import ctx, rows
from tests.integration.payments.support import API, INCENTIVES, NOW, if_match, ok
from tests.integration.tax_returns.test_tax_returns_api import (
    igst_claim as filed_claim,
)
from tests.integration.tax_returns.test_tax_returns_api import (
    line_for,
    register,
    second_entity,
    upload,
)
from tests.packs.gstr1_samples import GSTIN, OTHER_GSTIN, dump, gstr1

MISMATCH = "tax_return_mismatch"
MISSING = "tax_return_missing"
PRECHECK = {MISMATCH, MISSING}
RECHECKED = "GSTR-1 (Table 6A exports) for 2026-11 uploaded"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01: November 2026 is the last full month
        yield


async def igst_claim(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    """An IGST refund claim whose shipping bill has its LEO and EGM on file: nothing but the
    pre-check can block it."""
    made = await filed_claim(client, ws, **kw)
    filed = date.fromisoformat(made["sb"]["declaration_date"])
    sb_id = made["sb"]["id"]
    ok(await event(client, ws, sb_id, "leo", on=filed + timedelta(days=1)), 201)
    sb = ok(await event(client, ws, sb_id, "egm", on=filed + timedelta(days=2), ref="EGM-1"), 201)
    return {**made, "sb": sb}


async def get_claim(client: httpx.AsyncClient, ws: Workspace, made: dict[str, Any]) -> Any:
    return ok(await client.get(f"{INCENTIVES}/{made['claim']['id']}", headers=ws.headers()))


def codes(claim: dict[str, Any]) -> set[str]:
    return {b["code"] for b in claim["blockers"]}


async def audits(ws: Workspace, made: dict[str, Any]) -> list[str]:
    found = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_id = :id ORDER BY created_at, id",
        id=made["claim"]["id"],
    )
    return [str(s) for (s,) in found]


async def blocked_events(ws: Workspace, made: dict[str, Any]) -> int:
    [(n,)] = await rows(
        ws,
        "SELECT count(*) FROM domain_events WHERE subject_id = :id AND type = 'incentive.blocked'",
        id=made["claim"]["id"],
    )
    return int(n)


async def eligible(client: httpx.AsyncClient, ws: Workspace, *made: dict[str, Any]) -> None:
    for m in made:
        claim = await get_claim(client, ws, m)
        assert (claim["status"], claim["blockers"]) == ("eligible", []), claim


async def sql(ws: Workspace, statement: str, **params: Any) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


# ---------------------------------------------------------------- AC2: an upload blocks


async def test_upload_blocks_mismatched_and_missing_claims(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    b = await igst_claim(client, ws, issue_date="2026-11-10", sb_date="2026-11-12")
    c = await igst_claim(client, ws, issue_date="2026-11-15", sb_date="2026-11-16")
    october = await igst_claim(client, ws, issue_date="2026-10-30", sb_date="2026-11-02")
    await eligible(client, ws, a, b, c, october)
    before = {m["claim"]["id"]: len(await audits(ws, m)) for m in (a, b, c, october)}
    # Earlier blockers (the EGM pending before it was filed) raised their own events.
    events = {m["claim"]["id"]: await blocked_events(ws, m) for m in (a, b, c, october)}

    ok(
        await upload(
            client, ws.headers(), dump(gstr1(line_for(a, inum="EXP/26-27/14"), line_for(c)))
        ),
        201,
    )

    got_a = await get_claim(client, ws, a)
    assert got_a["status"] == "blocked"
    [blocker] = got_a["blockers"]
    assert blocker == {
        "code": MISMATCH,
        "message": "GSTR-1 (Table 6A exports) for 2026-11 doesn't match this export declaration, "
        "so the refund will be held. Amend the invoice number in GSTR-1 Table 9A in your next "
        "return, or correct the invoice here if ours is wrong. (refund error SB005)",
        "action": "none",
    }
    got_b = await get_claim(client, ws, b)
    assert got_b["status"] == "blocked"
    assert got_b["blockers"] == [
        {
            "code": MISSING,
            "message": f"GSTR-1 (Table 6A exports) for 2026-11 has no line for declaration "
            f"{b['sb']['number']}, so the refund will be held. Report the export in that return, "
            "or amend it in a later one.",
            "action": "none",
        }
    ]
    for made in (a, b):
        summaries = await audits(ws, made)
        assert len(summaries) == before[made["claim"]["id"]] + 1
        assert summaries[-1].endswith(f"re-checked: {RECHECKED}"), summaries[-1]
        assert await blocked_events(ws, made) == events[made["claim"]["id"]] + 1
    # Another period's claim and the matched claim: untouched.
    await eligible(client, ws, c, october)
    for made in (c, october):
        assert len(await audits(ws, made)) == before[made["claim"]["id"]]
        assert await blocked_events(ws, made) == events[made["claim"]["id"]]
    # A blocked claim can't be moved to claimed.
    r = await client.patch(
        f"{INCENTIVES}/{got_a['id']}",
        json={"status": "claimed"},
        headers=if_match(ws.headers(), got_a["version"]),
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "claim_blocked"


# ---------------------------------------------------------------- AC3: a corrected return clears


async def test_corrected_return_clears_blockers(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    b = await igst_claim(client, ws, issue_date="2026-11-10", sb_date="2026-11-12")
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a, inum="EXP/26-27/14")))), 201)
    assert codes(await get_claim(client, ws, a)) == {MISMATCH}
    assert codes(await get_claim(client, ws, b)) == {MISSING}
    v2 = ok(await upload(client, ws.headers(), dump(gstr1(line_for(a), line_for(b)))), 201)
    assert v2["version"] == 2
    await eligible(client, ws, a, b)
    for made in (a, b):
        assert (await audits(ws, made))[-1].endswith(f"re-checked: {RECHECKED}")


async def test_same_file_reevaluates_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    data = dump(gstr1(line_for(a, inum="EXP/26-27/14")))
    ok(await upload(client, ws.headers(), data), 201)
    blocked = await get_claim(client, ws, a)
    assert codes(blocked) == {MISMATCH}
    count = len(await audits(ws, a))
    raised = await blocked_events(ws, a)
    again = ok(await upload(client, ws.headers(), data), 200)
    assert again["version"] == 1
    assert len(await audits(ws, a)) == count
    assert (await get_claim(client, ws, a))["version"] == blocked["version"]
    assert await blocked_events(ws, a) == raised


# ---------------------------------------------------------------- AC4: our side fixed


async def test_fixing_our_record_clears_on_next_evaluation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a, inum="EXP/26-27/14")))), 201)
    blocked = await get_claim(client, ws, a)
    assert codes(blocked) == {MISMATCH}
    # Our invoice number was the wrong one (an issued invoice's number is locked in the API:
    # corrected in the record directly); the claim re-checks on its next write.
    await sql(ws, "UPDATE invoices SET ref = 'EXP/26-27/14' WHERE id = :id", id=a["invoice"]["id"])
    fixed = ok(
        await client.patch(
            f"{INCENTIVES}/{blocked['id']}",
            json={"notes": "Invoice number corrected to match GSTR-1"},
            headers=if_match(ws.headers(), blocked["version"]),
        )
    )
    assert (fixed["status"], fixed["blockers"]) == ("eligible", [])


async def test_customs_refresh_keeps_the_blocker(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Every re-evaluation carries the pre-check (review fix): a customs event on the bill
    re-evaluates the claim from the customs hook, and a note-only write re-evaluates it again;
    neither drops the tax-return blocker."""
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a, inum="EXP/26-27/14")))), 201)
    assert codes(await get_claim(client, ws, a)) == {MISMATCH}
    ok(await event(client, ws, a["sb"]["id"], "amendment", ref="AMD-1"), 201)
    after_customs = await get_claim(client, ws, a)
    assert (after_customs["status"], codes(after_customs)) == ("blocked", {MISMATCH})
    noted = ok(
        await client.patch(
            f"{INCENTIVES}/{after_customs['id']}",
            json={"notes": "Asked the CA to amend GSTR-1"},
            headers=if_match(ws.headers(), after_customs["version"]),
        )
    )
    assert (noted["status"], codes(noted)) == ("blocked", {MISMATCH})


# ---------------------------------------------------------------- AC5: no data, no block


async def test_no_upload_no_blocker(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    await eligible(client, ws, a)
    # A claim write with nothing uploaded for its GSTIN and period adds nothing.
    claim = await get_claim(client, ws, a)
    after = ok(
        await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={"notes": "Checked"},
            headers=if_match(ws.headers(), claim["version"]),
        )
    )
    assert (after["status"], after["blockers"]) == ("eligible", [])
    # Another GSTIN of the workspace uploaded (another entity): still nothing for this claim.
    other = await second_entity(client, ws)
    await register(ws, OTHER_GSTIN, entity_id=other)
    ok(await upload(client, ws.headers(), dump(gstr1(gstin=OTHER_GSTIN))), 201)
    await eligible(client, ws, a)
    # The shipment's other programmes have no tax-return kind: never a pre-check blocker.
    ok(await upload(client, ws.headers(), dump(gstr1())), 201)
    page = ok(
        await client.get(
            INCENTIVES, params={"shipment_id": a["shipment"]["id"]}, headers=ws.headers()
        )
    )
    for item in page["items"]:
        expected = {MISSING} if item["programme_code"] == "IGST_REFUND" else set()
        assert codes(item) & PRECHECK == expected, item


async def test_cancelled_declaration_no_precheck_blocker(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await register(ws, GSTIN)
    a = await filed_claim(client, ws)  # filed, not yet cleared: it can be cancelled
    r = await client.post(
        f"{API}/customs-declarations/{a['sb']['id']}/transitions",
        json={"to": "cancelled", "reason": "Raised in error"},
        headers=if_match(ws.headers(), a["sb"]["version"]),
    )
    assert r.status_code == 200, r.text
    ok(await upload(client, ws.headers(), dump(gstr1())), 201)
    claim = await get_claim(client, ws, a)
    assert "declaration_cancelled" in codes(claim)
    assert not codes(claim) & PRECHECK


# ---------------------------------------------------------------- AC6: isolation and scope


async def test_other_tenant_claims_untouched(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    count = len(await audits(ws, a))
    other = await make_workspace()
    await register(other, GSTIN)
    # Tenant B's return for the same GSTIN lacks A's bill: A is not B's claim.
    ok(await upload(client, other.headers(), dump(gstr1())), 201)
    await eligible(client, ws, a)
    assert len(await audits(ws, a)) == count
    # A's own return does block it.
    ok(await upload(client, ws.headers(), dump(gstr1())), 201)
    assert codes(await get_claim(client, ws, a)) == {MISSING}


async def test_only_the_gstin_entity_is_rechecked(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    other = await second_entity(client, ws)
    await register(ws, OTHER_GSTIN, entity_id=other)
    member, membership_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{membership_id}/entities",
            json={"entity_ids": [str(other)]},
            headers=ws.headers(),
        )
    )
    count = len(await audits(ws, a))
    # The restricted member uploads their entity's return: the default entity's claim stays.
    ok(await upload(client, member, dump(gstr1(gstin=OTHER_GSTIN))), 201)
    await eligible(client, ws, a)
    assert len(await audits(ws, a)) == count
    # Their upload of the default entity's return is refused, and changes nothing.
    r = await upload(client, member, dump(gstr1()))
    assert r.status_code == 403, r.text
    await eligible(client, ws, a)
    assert len(await audits(ws, a)) == count
