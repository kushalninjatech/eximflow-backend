"""Seed module `masters_extras` (#271): price lists, registrations, credit limits, KYC files and
product quality on the demo workspaces; a re-run creates nothing; writes carry the seeding user."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

import pytest

from app.core import clock
from app.seed.demo import DemoClient, DemoReport, DemoWorld
from app.seed.demo_data import DEMO_ORG, EU_ORG
from app.seed.modules.base import SeedContext
from app.seed.modules.masters_extras import MastersExtras
from app.seed.modules.refs import WorkspaceRefs
from app.seed.modules.runner import SKIPPED, module_rng, run_modules
from app.seed.modules.workspaces import resolve_workspaces


@pytest.fixture(scope="module")
async def seeded(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    """The module has run in both workspaces (once; the marker makes later runs a no-op)."""
    workspaces = await resolve_workspaces(demo_world.sessions)
    await run_modules(demo_world, workspaces, only={"masters_extras"}, modules=[MastersExtras])


@pytest.fixture
def api(seeded: None, demo_world: DemoWorld) -> DemoClient:
    return demo_world.client(DEMO_ORG, "demo_")


@pytest.fixture
def eu(seeded: None, demo_world: DemoWorld) -> DemoClient:
    return demo_world.client(EU_ORG, "demo_eu_")


async def _lists(api: DemoClient) -> dict[str, dict[str, Any]]:
    items = (await api.get("price-lists", limit=100, include_archived=True))["items"]
    return {i["name"]: i for i in items}


async def test_ac1_price_lists_with_lines_one_cloned_and_lookup(api: DemoClient) -> None:
    lists = await _lists(api)
    assert set(lists) == {
        "Standard price list",
        "Export price list USD",
        "Export price list EUR (draft for next year)",
    }
    standard, export = lists["Standard price list"], lists["Export price list USD"]
    clone = lists["Export price list EUR (draft for next year)"]
    assert (standard["currency"], export["currency"], clone["currency"]) == ("INR", "USD", "EUR")
    assert (standard["status"], export["status"], clone["status"]) == ("active", "active", "draft")
    assert [standard["line_count"], export["line_count"], clone["line_count"]] == [8, 8, 8]
    assert clone["cloned_from_id"] == export["id"]
    products = {p["sku"]: p for p in (await api.get("products", limit=200))["items"]}
    acetone = products["CHM-ACE-995"]["id"]

    usd = await api.get("price-lists/lookup", product=acetone, currency="USD")
    assert usd["found"] is True
    assert Decimal(usd["match"]["unit_price"]) == Decimal("1.0500")
    assert usd["match"]["price_list_name"] == "Export price list USD"
    inr = await api.get("price-lists/lookup", product=acetone, currency="INR")
    assert Decimal(inr["match"]["unit_price"]) == Decimal("88.2000")
    detail = await api.get(f"price-lists/{clone['id']}")
    line = next(r for r in detail["lines"] if r["sku"] == "CHM-ACE-995")
    assert Decimal(line["unit_price"]) == Decimal("0.97")  # 1.05 x 0.92, rounded to 0.01


async def test_ac1_importer_workspace_has_its_three_lists(eu: DemoClient) -> None:
    lists = await _lists(eu)
    assert len(lists) == 3
    assert {n: i["line_count"] for n, i in lists.items()} == {n: 1 for n in lists}
    assert lists["Standard price list"]["currency"] == "EUR"


@pytest.mark.parametrize("client", ["api", "eu"])
async def test_ac2_registrations_cover_every_pack_type(
    client: str, request: pytest.FixtureRequest
) -> None:
    api: DemoClient = request.getfixturevalue(client)
    offered = {t["code"] for t in (await api.get("registration-types"))["types"]}
    rows = (await api.get("registrations", include_archived=True, limit=200))["items"]
    assert {r["type_code"] for r in rows} == offered
    renewing = "RCMC" if client == "api" else "BTI"
    expiring = (await api.get("registrations", expiring_within_days=20, type_code=renewing))[
        "items"
    ]
    assert [r["number"] for r in expiring] == [f"{renewing}-SYN-0001"]
    assert expiring[0]["status"] == "expiring"
    by_number = {r["number"]: r for r in rows if r["type_code"] == renewing}
    assert by_number[f"{renewing}-SYN-0002"]["archived_at"] is not None
    assert by_number[f"{renewing}-SYN-0002"]["status"] == "expired"
    assert by_number[f"{renewing}-SYN-0003"]["archived_at"] is None
    assert by_number[f"{renewing}-SYN-0003"]["status"] == "active"


async def test_ac3_three_customers_have_limits_and_one_is_over(api: DemoClient) -> None:
    parties = (await api.get("parties", limit=200))["items"]
    customers = [p for p in parties if "customer" in p["roles"]]
    limits = {
        p["id"]: await api.get(f"parties/{p['id']}/credit-limits", user="finance")
        for p in customers
    }
    limited = [pid for pid, rows in limits.items() if rows]
    assert len(limited) == 3
    assert all(len(limits[pid]) == 1 for pid in limited)
    statuses: Counter[str] = Counter()
    over: dict[str, Any] = {}
    for pid in limited:
        exposure = await api.get(f"parties/{pid}/exposure", user="finance")
        statuses[exposure["status"]] += 1
        if exposure["status"] == "over_limit":
            over = exposure
    assert statuses == Counter({"over_limit": 1, "within_limit": 2})
    assert Decimal(over["headroom"]) < 0
    assert Decimal(over["total"]) > Decimal(over["limits"][0]["base_amount"])


async def test_ac4_kyc_files_and_product_quality(api: DemoClient) -> None:
    parties = {p["display_name"]: p for p in (await api.get("parties", limit=200))["items"]}
    rhein = await api.get(f"parties/{parties['Rhein Chemie']['id']}/kyc-documents")
    noor = await api.get(f"parties/{parties['Al Noor Foodstuff']['id']}/kyc-documents")
    assert rhein["kyc_status"] == "valid"
    assert {d["kind"] for d in rhein["items"]} == {"company_registration", "tax_registration"}
    assert noor["kyc_status"] == "expiring"
    licence = next(d for d in noor["items"] if d["kind"] == "trade_licence")
    assert (licence["status"], licence["days_to_expiry"]) == ("expiring", 20)
    assert all(d["expires_on"] for d in rhein["items"] + noor["items"])

    products = {p["sku"]: p for p in (await api.get("products", limit=200))["items"]}
    acetone, ethyl = products["CHM-ACE-995"]["id"], products["CHM-ETAC-IBC"]["id"]
    for pid, names in (
        (acetone, ["Assay", "Water", "Residue on evaporation", "Appearance"]),
        (ethyl, ["Assay", "Acidity as acetic acid", "Water"]),
    ):
        specs = (await api.get(f"products/{pid}/specs"))["items"]
        assert [(s["status"], s["revision"]) for s in specs] == [("active", 1)]
        assert [p["name"] for p in specs[0]["parameters"]] == names
    certs = {
        c["certificate_type"]: c
        for c in (await api.get(f"products/{acetone}/certificates"))["items"]
    }
    assert set(certs) == {"iso", "sds"}
    assert certs["sds"]["days_to_expiry"] == 700
    assert certs["sds"]["revision"] == "Rev 3"
    flange = products["ENG-FLG-150"]["id"]
    for pid, name in ((acetone, "Gujarat Solvents"), (flange, "Rajkot Forge")):
        rows = (await api.get(f"products/{pid}/suppliers"))["items"]
        assert [(r["supplier_id"], r["approval_status"]) for r in rows] == [
            (parties[name]["id"], "approved")
        ]
    suppliers = (await api.get(f"products/{acetone}/suppliers"))["items"]
    assert suppliers[0]["preferred"] is True


async def test_ac5_rerun_creates_nothing_and_writes_carry_the_seeding_users(
    seeded: None, demo_world: DemoWorld, api: DemoClient
) -> None:
    workspaces = await resolve_workspaces(demo_world.sessions)
    again = await run_modules(
        demo_world, workspaces, only={"masters_extras"}, modules=[MastersExtras]
    )
    assert again == {"masters_extras": {"meridian": SKIPPED, "nordhafen": SKIPPED}}
    # Past the marker too: the module looks every record up before creating it (in the two
    # workspaces it seeds; the #242 workspaces are not its own).
    own = [ws for ws in workspaces if ws.key in MastersExtras.workspaces]
    assert [ws.key for ws in own] == ["meridian", "nordhafen"]
    for ws in own:
        client = demo_world.client(ws.org, ws.prefix)
        try:
            now = clock.now()
            ctx = SeedContext(
                world=demo_world,
                ws=ws,
                api=client,
                now=now,
                today=now.date(),
                rng=module_rng("masters_extras", ws.key),
                refs=WorkspaceRefs(client),
            )
            assert await MastersExtras().run(ctx) == 0, ws.key
        finally:
            await client.http.aclose()

    users = await WorkspaceRefs(api).users()
    owner, finance = users["owner"]["user_id"], users["finance"]["user_id"]
    standard = (await _lists(api))["Standard price list"]
    trail = (await api.get("audit", subject_type="price_list", subject_id=standard["id"]))["items"]
    assert trail
    assert {e["actor_id"] for e in trail} == {owner}
    mine = (await api.get("audit", subject_type="party", actor_id=finance, limit=50))["items"]
    added = [e for e in mine if (e["summary"] or "").startswith("Credit limit added")]
    assert len(added) == 3


async def _over_limit_customer(api: DemoClient, parties: list[dict[str, Any]]) -> dict[str, Any]:
    over = []
    for p in parties:
        if "customer" not in p["roles"]:
            continue
        exposure = await api.get(f"parties/{p['id']}/exposure", user="finance")
        if exposure["status"] == "over_limit":
            over.append(p)
    assert len(over) == 1
    return over[0]


async def _trail(api: DemoClient, subject_type: str, subject_id: str) -> list[dict[str, Any]]:
    return (await api.get("audit", subject_type=subject_type, subject_id=subject_id, limit=100))[
        "items"
    ]


async def test_ac5_audit_actors_for_every_kind_of_write(
    seeded: None, api: DemoClient, eu: DemoClient
) -> None:
    users = await WorkspaceRefs(api).users()
    owner, finance = users["owner"]["user_id"], users["finance"]["user_id"]
    registration = (await api.get("registrations", type_code="RCMC"))["items"][0]
    trail = await _trail(api, "company_registration", registration["id"])
    assert trail
    assert {e["actor_id"] for e in trail} == {owner}

    parties = {p["display_name"]: p for p in (await api.get("parties", limit=200))["items"]}
    kyc = await _trail(api, "party", parties["Rhein Chemie"]["id"])
    added_kyc = [e for e in kyc if (e["summary"] or "").startswith("KYC file added")]
    assert len(added_kyc) == 2
    assert {e["actor_id"] for e in added_kyc} == {owner}

    products = {p["sku"]: p for p in (await api.get("products", limit=200))["items"]}
    quality = await _trail(api, "product", products["CHM-ACE-995"]["id"])
    written = [
        e
        for e in quality
        if any(k.startswith(("spec.", "certificate.", "supplier.")) for k in e["changes"])
    ]
    assert written
    assert {e["actor_id"] for e in written} == {owner}

    rates = (await api.get("fx-rates", user="finance"))["items"]
    assert rates
    for rate in rates:
        assert {e["actor_id"] for e in await _trail(api, "fx_rate", rate["id"])} == {finance}

    # The credit limit that was cut below the exposure: added, then updated, by finance.
    over = await _over_limit_customer(api, list(parties.values()))
    credit = [
        e
        for e in await _trail(api, "party", over["id"])
        if e["actor_id"] == finance and "credit_limit" in " ".join(e["changes"])
    ]
    assert len(credit) >= 2

    # Nordhafen: its two KYC parties hold their files, the second one expiring.
    eu_parties = {p["legal_name"]: p for p in (await eu.get("parties", limit=200))["items"]}
    first = await eu.get(f"parties/{eu_parties['Gujarat Solvents Pvt. Ltd.']['id']}/kyc-documents")
    second = await eu.get(f"parties/{eu_parties['Elbe Spedition GmbH']['id']}/kyc-documents")
    assert first["kyc_status"] == "valid"
    assert {d["kind"] for d in first["items"]} == {"company_registration", "tax_registration"}
    assert second["kyc_status"] == "expiring"
    assert {d["kind"] for d in second["items"]} == {"trade_licence", "identity_document"}


async def test_partial_run_resumes_and_puts_the_customer_over_its_limit_again(
    seeded: None, demo_world: DemoWorld, api: DemoClient
) -> None:
    parties = (await api.get("parties", limit=200))["items"]
    customers = [p for p in parties if "customer" in p["roles"]]
    over = await _over_limit_customer(api, customers)
    path = f"parties/{over['id']}/credit-limits"
    (limit,) = await api.get(path, user="finance")
    before = {
        p["id"]: len(await api.get(f"parties/{p['id']}/credit-limits", user="finance"))
        for p in customers
    }
    # An interrupted run: the cut never happened, the limit is above the exposure.
    exposure = await api.get(f"parties/{over['id']}/exposure", user="finance")
    roomy = Decimal(exposure["total"]) * 2
    await api.patch(
        path + f"/{limit['id']}", {"amount": str(roomy)}, limit["version"], user="finance"
    )
    assert (await api.get(f"parties/{over['id']}/exposure", user="finance"))["status"] == (
        "within_limit"
    )

    ws = next(w for w in await resolve_workspaces(demo_world.sessions) if w.key == "meridian")
    client = demo_world.client(ws.org, ws.prefix)
    try:
        now = clock.now()
        ctx = SeedContext(
            world=demo_world,
            ws=ws,
            api=client,
            now=now,
            today=now.date(),
            rng=module_rng("masters_extras", ws.key),
            refs=WorkspaceRefs(client),
        )
        assert await MastersExtras().run(ctx) == 0  # nothing new, but the cut is redone
    finally:
        await client.http.aclose()

    assert (await api.get(f"parties/{over['id']}/exposure", user="finance"))["status"] == (
        "over_limit"
    )
    after = {
        p["id"]: len(await api.get(f"parties/{p['id']}/credit-limits", user="finance"))
        for p in customers
    }
    assert after == before  # no fourth customer got a limit
