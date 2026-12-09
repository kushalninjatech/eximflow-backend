"""What accountants change in Tally comes back (ticket #675, ADR 0733): renames followed, new
ledgers and stock items matched, a review list for the rest, a names export once a day. Names
arrive through the bridge API exactly as the bridge reports them. All data is synthetic."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.support import API, FX, customer, invoice, post, sales_order
from tests.integration.tally.support import (
    BRIDGE,
    TALLY,
    bridge,
    created,
    execute,
    lease,
    mappings,
    ready,
    reconcile,
    report,
    scalar,
    set_mapping,
)

REVIEWS = f"{TALLY}/reviews"
DEBTORS, CREDITORS = "Sundry Debtors", "Sundry Creditors"


def _name(name: str, parent: str | None = CREDITORS, guid: str | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {"name": name, "parent": parent}
    if guid is not None:
        row["guid"] = guid
    return row


async def _supplier(
    client: httpx.AsyncClient,
    ws: Workspace,
    legal: str,
    *,
    display: str | None = None,
    role: str = "supplier",
) -> str:
    body: dict[str, Any] = {"legal_name": legal, "roles": [role], "country": "IN"}
    if display:
        body["display_name"] = display
    return str((await post(client, f"{API}/parties", body, ws.headers()))["id"])


async def _product(client: httpx.AsyncClient, ws: Workspace, name: str, sku: str) -> str:
    body = {"sku": sku, "name": name, "category": "other", "unit": "MTR"}
    return str((await post(client, f"{API}/products", body, ws.headers()))["id"])


async def _read_back(
    client: httpx.AsyncClient, ws: Workspace, token: str, **masters: list[dict[str, Any]]
) -> dict[str, Any]:
    """Ask for a names export, lease it and report `masters` (kinds left out are empty lists)."""
    r = await client.post(f"{TALLY}/masters/refresh", headers=ws.headers())
    assert r.status_code == 202, r.text
    [job] = (await lease(client, token))["jobs"]
    [item] = [i for i in job["items"] if i["op"] == "masters.export"]
    body = {"ledger": [], "group": [], "voucher_type": [], "stock_item": [], **masters}
    return await report(
        client, token, job["id"], [{"id": item["id"], "outcome": "exported", "masters": body}]
    )


async def _link(
    ws: Workspace, party_id: str, name: str, guid: str | None = None, by_sync: bool = False
) -> None:
    await execute(
        ws,
        "INSERT INTO tally_party_ledgers (id, tenant_id, party_id, ledger_name, created_by_sync,"
        " synced_version, tally_guid) VALUES (gen_random_uuid(), :t, :p, :n, :s, 0, :g)",
        t=ws.tenant_id,
        p=party_id,
        n=name,
        s=by_sync,
        g=guid,
    )


async def _reviews(client: httpx.AsyncClient, ws: Workspace, **params: Any) -> list[dict[str, Any]]:
    r = await client.get(REVIEWS, params=params or None, headers=ws.headers())
    assert r.status_code == 200, r.text
    items: list[dict[str, Any]] = r.json()["items"]
    return items


async def _resolve(
    client: httpx.AsyncClient,
    ws: Workspace,
    review_id: str,
    body: dict[str, Any],
    code: int = 200,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    r = await client.post(
        f"{REVIEWS}/{review_id}/resolve", json=body, headers=headers or ws.headers()
    )
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


async def _audits(ws: Workspace, subject_id: str, summary_like: str) -> int:
    return int(
        await scalar(
            ws,
            "SELECT count(*) FROM audit_log WHERE subject_id = :s AND summary LIKE :l",
            s=subject_id,
            l=summary_like,
        )
    )


async def _events(ws: Workspace, event: str) -> int:
    return int(await scalar(ws, "SELECT count(*) FROM domain_events WHERE type = :t", t=event))


async def _link_row(ws: Workspace, party_id: str) -> tuple[str, str | None, bool]:
    name = await scalar(
        ws, "SELECT ledger_name FROM tally_party_ledgers WHERE party_id = :p", p=party_id
    )
    guid = await scalar(
        ws, "SELECT tally_guid FROM tally_party_ledgers WHERE party_id = :p", p=party_id
    )
    by_sync = await scalar(
        ws, "SELECT created_by_sync FROM tally_party_ledgers WHERE party_id = :p", p=party_id
    )
    return str(name), guid, bool(by_sync)


async def _has_link(ws: Workspace, party_id: str) -> bool:
    n = await scalar(ws, "SELECT count(*) FROM tally_party_ledgers WHERE party_id = :p", p=party_id)
    return int(n) > 0


# ================================================================ renames and missing


async def test_guid_rename_follows_the_ledger(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    rate = {"base": "USD", "quote": "INR", "rate_date": "2026-11-19", "rate": "84.25"}
    await post(client, FX, {**rate, "source": "reference"}, ws.headers())
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    await invoice(client, ws, so["id"], issue_date="2026-11-20")
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    ledger = job["items"][0]["ledger"]
    old = ledger["name"]
    await report(client, token, job["id"], [created(i["id"]) for i in job["items"]])
    assert (await _link_row(ws, cust))[0] == old
    # The accountant's override names the same ledger; Tally's GUID is known from the first export.
    await set_mapping(client, ws, party_ledgers={cust: old})
    await execute(
        ws, "UPDATE tally_party_ledgers SET tally_guid = 'g1' WHERE party_id = :p", p=cust
    )
    before, _ = await mappings(client, ws)

    new = f"{old} LLC"
    await _read_back(client, ws, token, ledger=[_name(new, DEBTORS, "g1")])

    assert await _link_row(ws, cust) == (new, "g1", True)
    after, _ = await mappings(client, ws)
    assert after["party_ledgers"] == {cust: new}
    assert after["version"] == before["version"] + 1
    assert await _audits(ws, cust, "%renamed%") == 1
    assert await _events(ws, "tally.ledger_renamed") == 1
    payload = await scalar(
        ws, "SELECT payload::text FROM domain_events WHERE type = 'tally.ledger_renamed'"
    )
    assert old in payload
    assert new in payload
    assert cust in payload
    # Reporting the same names again changes nothing and writes nothing more.
    await _read_back(client, ws, token, ledger=[_name(new, DEBTORS, "g1")])
    assert await _events(ws, "tally.ledger_renamed") == 1
    assert await _reviews(client, ws) == []

    # The next sales voucher for that customer posts to the new name.
    so2 = await sales_order(client, ws, cust)
    await invoice(client, ws, so2["id"], issue_date="2026-11-21")
    await reconcile(ws)
    [job2] = (await lease(client, token))["jobs"]
    [voucher] = [i for i in job2["items"] if i["op"] == "voucher.create"]
    assert voucher["voucher"]["entries"][0]["ledger"] == new
    assert all(i["op"] != "ledger.upsert" for i in job2["items"])


async def test_guid_learned_missing_reviewed_empty_ignored(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    learned = await _supplier(client, ws, "Acme Supplier Synthetic")
    without_guid = await _supplier(client, ws, "Plain Link Synthetic")
    await _link(ws, learned, "Acme Supplier Synthetic")
    await _link(ws, without_guid, "Plain Link Synthetic")

    # A linked name appears with a GUID: stored on the link; no change in name, no review.
    await _read_back(
        client,
        ws,
        token,
        ledger=[
            _name("Acme Supplier Synthetic", CREDITORS, "g9"),
            _name("Plain Link Synthetic", CREDITORS),
        ],
    )
    assert await _link_row(ws, learned) == ("Acme Supplier Synthetic", "g9", False)
    assert (await _link_row(ws, without_guid))[1] is None
    assert await _reviews(client, ws) == []

    # An empty ledger list is "not exported": nothing changes, the names we hold stay.
    await _read_back(client, ws, token)
    assert await _reviews(client, ws) == []
    current, _ = await mappings(client, ws)
    assert [m["name"] for m in current["tally"]["ledgers"]] == [
        "Acme Supplier Synthetic",
        "Plain Link Synthetic",
    ]

    # A later non-empty export without either name or GUID: one review per vanished link.
    other = [_name("Somebody Else", CREDITORS, "g-other")]
    await _read_back(client, ws, token, ledger=other)
    rows = await _reviews(client, ws)
    assert sorted((r["tally_name"], r["reason"], r["kind"]) for r in rows) == [
        ("Acme Supplier Synthetic", "missing", "ledger"),
        ("Plain Link Synthetic", "missing", "ledger"),
    ]
    assert {r["party_id"] for r in rows} == {learned, without_guid}
    # Not two on the next export, and the empty one still changes nothing.
    await _read_back(client, ws, token, ledger=other)
    await _read_back(client, ws, token)
    assert len(await _reviews(client, ws)) == 2
    # The links themselves are untouched: a person decides.
    assert (await _link_row(ws, learned))[0] == "Acme Supplier Synthetic"


# ================================================================ new names


async def test_new_ledger_unique_match_and_ambiguous_review(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    shree = await _supplier(client, ws, "Shree Polymers Pvt Ltd")
    patel_1 = await _supplier(client, ws, "Patel Traders")
    patel_2 = await _supplier(client, ws, "Patel Trading Co", display="PATEL TRADERS")
    zed = await _supplier(client, ws, "Zed Corp", role="customer")
    only_customer = await _supplier(client, ws, "Debtor Only Synthetic", role="customer")

    shree_ledger = _name("SHREE POLYMERS PVT. LTD.", CREDITORS, "g-shree")
    patel_ledger = _name("Patel Traders", CREDITORS, "g-patel")
    await _read_back(
        client,
        ws,
        token,
        ledger=[
            shree_ledger,
            patel_ledger,
            _name("Zed Corp", "Duties & Taxes"),  # another group: ignored
            _name("Debtor Only Synthetic", CREDITORS),  # a customer is not a creditor
            _name("Nobody We Know", CREDITORS),  # no such party: nothing
        ],
    )
    assert await _link_row(ws, shree) == ("SHREE POLYMERS PVT. LTD.", "g-shree", False)
    assert await _audits(ws, shree, "%Linked to the Tally ledger%") == 1
    assert await _events(ws, "tally.ledger_matched") == 1
    for pid in (patel_1, patel_2, zed, only_customer):
        assert not await _has_link(ws, pid)
    [review] = await _reviews(client, ws)
    assert (review["kind"], review["reason"], review["tally_name"]) == (
        "ledger",
        "ambiguous",
        "Patel Traders",
    )
    assert review["tally_parent"] == CREDITORS
    assert {c["id"] for c in review["candidates"]} == {patel_1, patel_2}
    assert review["party_id"] is None
    assert review["status"] == "open"

    # The same export again: nothing more is linked or opened.
    await _read_back(client, ws, token, ledger=[shree_ledger, patel_ledger])
    assert len(await _reviews(client, ws)) == 1
    assert await _events(ws, "tally.ledger_matched") == 1

    # A person's override counts as a link: it is never auto-linked to another ledger.
    taken = await _supplier(client, ws, "Override Holder Synthetic")
    await set_mapping(client, ws, party_ledgers={taken: "Some Existing Ledger"})
    await _read_back(
        client,
        ws,
        token,
        ledger=[shree_ledger, patel_ledger, _name("Override Holder Synthetic", CREDITORS)],
    )
    assert not await _has_link(ws, taken)
    assert len(await _reviews(client, ws)) == 1


async def test_a_customer_ledger_under_the_debtors_group_matches_a_customer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    cust = await _supplier(client, ws, "Rhein Chemie Synthetic GmbH", role="customer")
    await _read_back(client, ws, token, ledger=[_name("RHEIN CHEMIE SYNTHETIC GMBH", DEBTORS)])
    assert await _link_row(ws, cust) == ("RHEIN CHEMIE SYNTHETIC GMBH", None, False)


async def test_stock_items_match_products(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    canvas = await _product(client, ws, "Canvas 10 oz", "CNV-10")
    by_sku = await _product(client, ws, "Something Else", "ZIP-1")
    roll_1 = await _product(client, ws, "Roll X", "ROLL-1")
    roll_2 = await _product(client, ws, "Roll X", "ROLL-2")

    await _read_back(
        client,
        ws,
        token,
        stock_item=[
            _name("Canvas 10 oz", "Fabrics", "s1"),
            _name("zip 1", "Fabrics"),
            _name("Roll X", "Fabrics"),
            _name("Unknown Item", None),
        ],
    )

    async def stock(product_id: str) -> tuple[str, str | None, str]:
        sql = "SELECT {} FROM tally_stock_item_links WHERE product_id = :p"
        return (
            str(await scalar(ws, sql.format("stock_item_name"), p=product_id)),
            await scalar(ws, sql.format("tally_guid"), p=product_id),
            str(await scalar(ws, sql.format("matched_by"), p=product_id)),
        )

    assert await stock(canvas) == ("Canvas 10 oz", "s1", "auto")
    assert await stock(by_sku) == ("zip 1", None, "auto")
    assert await _events(ws, "tally.stock_item_matched") == 2
    assert await _audits(ws, canvas, "%Linked to the Tally stock item%") == 1
    for pid in (roll_1, roll_2):
        assert (
            await scalar(
                ws, "SELECT count(*) FROM tally_stock_item_links WHERE product_id = :p", p=pid
            )
            == 0
        )
    [review] = await _reviews(client, ws, kind="stock_item")
    assert (review["reason"], review["tally_name"]) == ("ambiguous", "Roll X")
    assert {c["id"] for c in review["candidates"]} == {roll_1, roll_2}
    assert await _reviews(client, ws, kind="ledger") == []

    # A rename in Tally (same GUID) follows.
    await _read_back(client, ws, token, stock_item=[_name("Canvas 10 oz Heavy", "Fabrics", "s1")])
    assert (await stock(canvas))[0] == "Canvas 10 oz Heavy"
    assert await _events(ws, "tally.stock_item_renamed") == 1
    # The zip item (no GUID) and the Roll item are not in that export: reviewed as missing.
    missing = {r["tally_name"] for r in await _reviews(client, ws) if r["reason"] == "missing"}
    assert missing == {"zip 1"}


# ================================================================ resolving


async def test_resolve_link_ignore_and_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    await _supplier(client, ws, "Patel Traders")
    p2 = await _supplier(client, ws, "Patel Trading Co", display="Patel Traders")
    k1 = await _supplier(client, ws, "Kumar Metals")
    k2 = await _supplier(client, ws, "Kumar Metals Co", display="KUMAR METALS")
    held = await _supplier(client, ws, "Already Linked Synthetic")
    await _link(ws, held, "Existing Ledger")
    gone = await _supplier(client, ws, "Vanished Synthetic")
    await _link(ws, gone, "Vanished Ledger", "g-v")
    await set_mapping(client, ws, party_ledgers={gone: "Vanished Ledger"})
    await _read_back(
        client,
        ws,
        token,
        ledger=[
            _name("Patel Traders", CREDITORS, "g-p"),
            _name("Kumar Metals", CREDITORS),
            _name("Existing Ledger", CREDITORS),
            _name("Renamed Elsewhere", CREDITORS),
        ],
    )
    rows = {r["tally_name"]: r for r in await _reviews(client, ws)}
    assert set(rows) == {"Patel Traders", "Kumar Metals", "Vanished Ledger"}
    patel, kumar, missing = rows["Patel Traders"], rows["Kumar Metals"], rows["Vanished Ledger"]

    # Link: the party is linked, the row closed with who and when.
    done = await _resolve(client, ws, patel["id"], {"action": "link", "party_id": p2})
    assert (done["status"], done["resolved_by"]) == ("linked", str(ws.owner_id))
    assert done["resolved_at"] is not None
    assert done["party_id"] == p2
    assert await _link_row(ws, p2) == ("Patel Traders", "g-p", False)
    assert await _events(ws, "tally.review_resolved") == 1
    assert (
        await _audits(ws, patel["id"], "%reviewed%")
        + await scalar(ws, "SELECT count(*) FROM audit_log WHERE summary LIKE '%reviewed%'")
        >= 1
    )
    assert [r["id"] for r in await _reviews(client, ws, status="linked")] == [patel["id"]]
    # A closed row stays closed.
    again = await _resolve(client, ws, patel["id"], {"action": "ignore"}, 409)
    assert again["details"]["code"] == "review_closed"

    # The party must not have a link already; the target must be there.
    taken = await _resolve(client, ws, kumar["id"], {"action": "link", "party_id": held}, 409)
    assert taken["details"]["code"] == "party_already_linked"
    required = await _resolve(client, ws, kumar["id"], {"action": "link"}, 422)
    assert required["details"]["code"] == "resolve_target_required"
    unknown_party = str(uuid.uuid4())
    await _resolve(client, ws, kumar["id"], {"action": "link", "party_id": unknown_party}, 422)
    # Ignore closes it; the same name never reopens, a new export notwithstanding.
    ignored = await _resolve(client, ws, kumar["id"], {"action": "ignore"})
    assert ignored["status"] == "ignored"
    assert not await _has_link(ws, k1)
    assert not await _has_link(ws, k2)
    await _read_back(
        client,
        ws,
        token,
        ledger=[
            _name("Kumar Metals", CREDITORS),
            _name("Renamed Elsewhere", CREDITORS),
            _name("Patel Traders", CREDITORS, "g-p"),
            _name("Existing Ledger", CREDITORS),
        ],
    )
    assert all(r["tally_name"] != "Kumar Metals" for r in await _reviews(client, ws))

    # Missing: re-point the link to a name in the latest export.
    not_there = await _resolve(
        client, ws, missing["id"], {"action": "link", "tally_name": "Nope"}, 422
    )
    assert not_there["details"]["code"] == "tally_name_unknown"
    need_name = await _resolve(client, ws, missing["id"], {"action": "link"}, 422)
    assert need_name["details"]["code"] == "resolve_target_required"
    await _resolve(client, ws, missing["id"], {"action": "link", "tally_name": "Renamed Elsewhere"})
    assert (await _link_row(ws, gone))[0] == "Renamed Elsewhere"
    current, _ = await mappings(client, ws)
    assert current["party_ledgers"][gone] == "Renamed Elsewhere"


async def test_resolve_a_stock_item_review(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    roll_1 = await _product(client, ws, "Roll X", "ROLL-1")
    roll_2 = await _product(client, ws, "Roll X", "ROLL-2")
    await _read_back(client, ws, token, stock_item=[_name("Roll X", "Fabrics", "s-r")])
    [review] = await _reviews(client, ws, kind="stock_item")
    # A party id is no answer to a stock item.
    await _resolve(client, ws, review["id"], {"action": "link", "party_id": roll_1}, 422)
    done = await _resolve(client, ws, review["id"], {"action": "link", "product_id": roll_2})
    assert done["product_id"] == roll_2
    sql = "SELECT {} FROM tally_stock_item_links WHERE product_id = :p"
    assert await scalar(ws, sql.format("matched_by"), p=roll_2) == "person"
    assert await scalar(ws, sql.format("tally_guid"), p=roll_2) == "s-r"
    # The name now belongs to a link: the same export opens nothing new.
    await _read_back(client, ws, token, stock_item=[_name("Roll X", "Fabrics", "s-r")])
    assert await _reviews(client, ws) == []


# ================================================================ daily refresh


async def test_lease_queues_a_daily_names_export(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    assert (await lease(client, token))["jobs"] == []  # just read: nothing to ask for

    await execute(ws, "UPDATE tally_settings SET masters_synced_at = now() - interval '23 hours'")
    assert (await lease(client, token))["jobs"] == []

    await execute(ws, "UPDATE tally_sync_items SET created_at = now() - interval '26 hours'")
    await execute(ws, "UPDATE tally_settings SET masters_synced_at = now() - interval '25 hours'")
    [job] = (await lease(client, token))["jobs"]
    assert [i["op"] for i in job["items"]] == ["masters.export"]
    # One at a time: the open export is reused, never a second.
    assert (await lease(client, token))["jobs"] == []
    body = {"ledger": [], "group": [], "voucher_type": [], "stock_item": []}
    await report(
        client,
        token,
        job["id"],
        [{"id": job["items"][0]["id"], "outcome": "exported", "masters": body}],
    )
    assert (await lease(client, token))["jobs"] == []

    # Never read at all (NULL): asked for too.
    await execute(ws, "UPDATE tally_sync_items SET created_at = now() - interval '26 hours'")
    await execute(ws, "UPDATE tally_settings SET masters_synced_at = NULL")
    [again] = (await lease(client, token))["jobs"]
    assert [i["op"] for i in again["items"]] == ["masters.export"]


async def test_a_rejected_export_is_not_asked_for_again_until_the_window_passes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    await execute(ws, "UPDATE tally_sync_items SET created_at = now() - interval '26 hours'")
    await execute(ws, "UPDATE tally_settings SET masters_synced_at = now() - interval '25 hours'")
    [job] = (await lease(client, token))["jobs"]
    [item] = job["items"]
    assert item["op"] == "masters.export"
    await report(
        client, token, job["id"], [{"id": item["id"], "outcome": "rejected", "message": "no"}]
    )
    # Tally said no: later polls do not queue another one.
    for _ in range(2):
        assert (await lease(client, token))["jobs"] == []
    count = "SELECT count(*) FROM tally_sync_items WHERE kind = 'export_masters'"
    before = int(await scalar(ws, count))
    # After the window, one new export (the rejected one is finished, not reused).
    await execute(ws, "UPDATE tally_sync_items SET created_at = now() - interval '26 hours'")
    [again] = (await lease(client, token))["jobs"]
    assert [i["op"] for i in again["items"]] == ["masters.export"]
    assert int(await scalar(ws, count)) == before + 1


async def test_a_name_already_another_partys_ledger_is_not_repointed_to(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    gone = await _supplier(client, ws, "Vanished Synthetic")
    other = await _supplier(client, ws, "Holder Synthetic")
    twin = await _supplier(client, ws, "Twin Synthetic")
    await _link(ws, gone, "Vanished Ledger", "g-v")
    await _link(ws, other, "Held Ledger")
    await _link(ws, twin, "Vanished Ledger")  # two records on one Tally name
    await _read_back(
        client, ws, token, ledger=[_name("Held Ledger", CREDITORS), _name("Else", CREDITORS)]
    )
    # One missing row per linked record, though they share the name.
    rows = await _reviews(client, ws)
    assert sorted(r["party_id"] for r in rows) == sorted([gone, twin])
    [review] = [r for r in rows if r["party_id"] == gone]
    clash = await _resolve(
        client, ws, review["id"], {"action": "link", "tally_name": "Held Ledger"}, 409
    )
    assert clash["details"]["code"] == "ledger_already_linked"
    assert (await _link_row(ws, gone))[0] == "Vanished Ledger"
    await _resolve(client, ws, review["id"], {"action": "link", "tally_name": "Else"})
    assert (await _link_row(ws, gone))[0] == "Else"


async def test_no_daily_export_while_sync_is_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    await set_mapping(client, ws, enabled=False)
    await execute(ws, "UPDATE tally_settings SET masters_synced_at = now() - interval '48 hours'")
    # Off: only a name export someone asked for is handed out (register asks once at start).
    assert (await lease(client, token))["jobs"] == []


# ================================================================ isolation, permissions, protocol


async def test_other_workspace_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    token = await ready(client, ws)
    await _supplier(client, ws, "Patel Traders")
    await _supplier(client, ws, "Patel Trading Co", display="PATEL TRADERS")
    await _read_back(client, ws, token, ledger=[_name("Patel Traders", CREDITORS)])
    [review] = await _reviews(client, ws)

    assert await _reviews(client, other_ws) == []
    r = await client.post(
        f"{REVIEWS}/{review['id']}/resolve", json={"action": "ignore"}, headers=other_ws.headers()
    )
    assert r.status_code == 404
    # Untouched for its own workspace.
    assert [r["status"] for r in await _reviews(client, ws)] == ["open"]


@pytest.mark.parametrize(
    ("role", "read", "write"),
    [
        (Role.FINANCE, 200, 200),
        (Role.ADMIN, 200, 403),
        (Role.SALES, 403, 403),
        (Role.VIEWER, 403, 403),
    ],
)
async def test_resolve_needs_finance_write(
    client: httpx.AsyncClient, ws: Workspace, role: Role, read: int, write: int
) -> None:
    token = await ready(client, ws)
    await _supplier(client, ws, "Patel Traders")
    await _supplier(client, ws, "Patel Trading Co", display="PATEL TRADERS")
    await _read_back(client, ws, token, ledger=[_name("Patel Traders", CREDITORS)])
    [review] = await _reviews(client, ws)
    member = await ws.add_member(role)
    assert (await client.get(REVIEWS, headers=member)).status_code == read
    r = await client.post(
        f"{REVIEWS}/{review['id']}/resolve", json={"action": "ignore"}, headers=member
    )
    assert r.status_code == write
    if write == 403:
        assert [x["status"] for x in await _reviews(client, ws)] == ["open"]


async def test_review_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    for i in range(3):
        await _supplier(client, ws, f"Twin {i} Traders")
        await _supplier(client, ws, f"Twin {i} Trading Co", display=f"TWIN {i} TRADERS")
    await _product(client, ws, "Roll X", "ROLL-1")
    await _product(client, ws, "Roll X", "ROLL-2")
    await _read_back(
        client,
        ws,
        token,
        ledger=[_name(f"Twin {i} Traders", CREDITORS) for i in range(3)],
        stock_item=[_name("Roll X")],
    )
    r = await client.get(REVIEWS, params={"limit": 2}, headers=ws.headers())
    page = r.json()
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = (
        await client.get(
            REVIEWS, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    ).json()
    assert len(rest["items"]) == 2
    assert rest["next_cursor"] is None
    assert len(await _reviews(client, ws, kind="ledger")) == 3
    assert len(await _reviews(client, ws, kind="stock_item")) == 1
    assert await _reviews(client, ws, status="ignored") == []
    r = await client.get(REVIEWS, params={"kind": "group"}, headers=ws.headers())
    assert r.status_code == 422


async def test_results_with_and_without_guid(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    # With GUIDs (a bridge from #676 on): stored next to the name.
    await _read_back(
        client,
        ws,
        token,
        ledger=[_name("With Guid", CREDITORS, "0b6c1f7e-0000-4000-8000-00000a41")],
    )
    assert (
        await scalar(ws, "SELECT guid FROM tally_masters WHERE name = 'With Guid'")
        == "0b6c1f7e-0000-4000-8000-00000a41"
    )
    # Without (an older bridge): still accepted.
    await _read_back(client, ws, token, ledger=[_name("Without Guid", CREDITORS)])
    assert await scalar(ws, "SELECT guid FROM tally_masters WHERE name = 'Without Guid'") is None
    # A GUID that is too long, or a key we don't know, is a 422 and records nothing.
    r = await client.post(f"{TALLY}/masters/refresh", headers=ws.headers())
    assert r.status_code == 202
    [job] = (await lease(client, token))["jobs"]
    item_id = job["items"][0]["id"]
    for bad in ({"name": "X", "guid": "g" * 65}, {"name": "X", "uuid": "g"}):
        body = {"items": [{"id": item_id, "outcome": "exported", "masters": {"ledger": [bad]}}]}
        r = await client.post(f"{BRIDGE}/jobs/{job['id']}/result", json=body, headers=bridge(token))
        assert r.status_code == 422, r.text
    assert await scalar(ws, "SELECT count(*) FROM tally_masters WHERE name = 'X'") == 0


async def test_a_guid_reported_for_two_names_is_no_guid(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    await _read_back(
        client, ws, token, ledger=[_name("One", CREDITORS, "dup"), _name("Two", CREDITORS, "dup")]
    )
    assert await scalar(ws, "SELECT count(*) FROM tally_masters WHERE guid IS NOT NULL") == 0
