"""Leases and results (ADR 0116): idempotent results, every failure path, lease expiry, masters
export, and a key from one workspace never touching another's work. All data is synthetic."""

from __future__ import annotations

from typing import Any

import httpx

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.payments.support import customer
from tests.integration.tally.support import (
    BRIDGE,
    SYNC_LOG,
    TALLY,
    bridge,
    created,
    execute,
    lease,
    mappings,
    new_key,
    ready,
    reconcile,
    register,
    report,
    scalar,
    set_mapping,
    sync_log,
)


async def _ledger_job(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, dict[str, Any]]:
    """Sync on, a customer queued as a ledger, one leased job holding it."""
    token = await ready(client, ws)
    await customer(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    assert [i["op"] for i in job["items"]] == ["ledger.upsert"]
    return token, job


async def test_the_same_result_twice_answers_the_same_and_a_different_one_conflicts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _ledger_job(client, ws)
    [item] = job["items"]
    first = await report(client, token, job["id"], [created(item["id"])])
    again = await report(client, token, job["id"], [created(item["id"])])
    assert again == first
    r = await client.post(
        f"{BRIDGE}/jobs/{job['id']}/result",
        json={"items": [created(item["id"], tally_id="999")]},
        headers=bridge(token),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "job_already_reported"


async def test_results_are_validated(client: httpx.AsyncClient, ws: Workspace) -> None:
    token, job = await _ledger_job(client, ws)
    [item] = job["items"]
    url = f"{BRIDGE}/jobs/{job['id']}/result"
    stranger = "0193a9f0-1c00-7000-8000-0000000000ff"
    bodies: list[dict[str, Any]] = [
        {"items": [created(stranger)]},
        {"items": [{"id": item["id"], "outcome": "exported", "masters": {}}]},
        {"items": [{"id": item["id"], "outcome": "teleported"}]},
        {"items": [created(item["id"]), created(item["id"])]},
        {"items": [{**created(item["id"]), "surprise": True}]},
    ]
    for body in bodies:
        r = await client.post(url, json=body, headers=bridge(token))
        assert r.status_code == 422, (body, r.text)
    # Nothing was recorded by the refused bodies.
    [ledger] = await sync_log(client, ws, kind="ledger")
    assert ledger["status"] == "leased"
    assert (
        await client.post(
            f"{BRIDGE}/jobs/{stranger}/result", json={"items": []}, headers=bridge(token)
        )
    ).status_code == 404


async def test_unreachable_tally_backs_off_and_partial_results_release_the_rest(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    await customer(client, ws)
    await customer(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    first, second = job["items"]
    result = await report(
        client,
        token,
        job["id"],
        [{"id": first["id"], "outcome": "unreachable", "message": "connection refused"}],
    )
    assert result["items"] == [{"id": first["id"], "status": "pending"}]
    assert result["released"] == [second["id"]]
    items = {i["id"]: i for i in await sync_log(client, ws, kind="ledger")}
    assert items[first["id"]]["error_code"] == "tally_unreachable"
    assert items[first["id"]]["next_attempt_at"] > items[second["id"]]["next_attempt_at"]
    # The released one is leased again at once; the unreachable one waits for its backoff.
    [again] = (await lease(client, token))["jobs"]
    assert [i["id"] for i in again["items"]] == [second["id"]]


async def test_in_doubt_needs_a_person_who_can_confirm_it_is_in_tally(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _ledger_job(client, ws)
    [item] = job["items"]
    await report(client, token, job["id"], [{"id": item["id"], "outcome": "in_doubt"}])
    [ledger] = await sync_log(client, ws, kind="ledger")
    assert ledger["status"] == "needs_attention"
    assert ledger["error_code"] == "in_doubt"
    assert "Day Book" in ledger["error_message"]
    assert (await lease(client, token))["jobs"] == []

    r = await client.post(
        f"{SYNC_LOG}/{item['id']}/retry", json={"confirm_in_tally": True}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "succeeded"
    again = await client.post(
        f"{SYNC_LOG}/{item['id']}/retry", json={"confirm_in_tally": True}, headers=ws.headers()
    )
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "not_in_doubt"
    assert (await client.post(f"{SYNC_LOG}/{item['id']}/retry", headers=ws.headers())).json()[
        "details"
    ]["code"] == "not_retryable"


async def test_a_rejected_item_retried_carries_a_new_generation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _ledger_job(client, ws)
    [item] = job["items"]
    await report(
        client,
        token,
        job["id"],
        [{"id": item["id"], "outcome": "rejected", "line_errors": ["Rhein already exists"]}],
    )
    [ledger] = await sync_log(client, ws, kind="ledger")
    assert (ledger["status"], ledger["error_code"]) == ("failed", "duplicate_ledger")
    r = await client.post(f"{SYNC_LOG}/{item['id']}/retry", headers=ws.headers())
    assert r.json()["generation"] == 1
    [again] = (await lease(client, token))["jobs"]
    assert again["items"][0]["generation"] == 1
    retried = await scalar(
        ws,
        "SELECT count(*) FROM audit_log WHERE subject_id = :id AND summary LIKE 'Tally sync of%'",
        id=item["id"],
    )
    assert retried == 1


async def test_an_expired_lease_goes_back_to_the_queue(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _ledger_job(client, ws)
    await execute(
        ws,
        "UPDATE tally_jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
        id=job["id"],
    )
    [again] = (await lease(client, token))["jobs"]
    assert again["id"] != job["id"]
    assert [i["id"] for i in again["items"]] == [i["id"] for i in job["items"]]
    assert await scalar(ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job["id"]) == (
        "expired"
    )
    attempts = await scalar(
        ws, "SELECT attempts FROM tally_sync_items WHERE id = :id", id=job["items"][0]["id"]
    )
    assert attempts == 2
    # The expired job's late answer no longer settles the re-leased item.
    late = await report(client, token, job["id"], [created(job["items"][0]["id"])])
    assert late["items"][0]["status"] == "leased"


async def test_masters_export_feeds_the_mapping_and_matches_existing_ledgers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await set_mapping(client, ws)
    token = str((await new_key(client, ws))["token"])
    await register(client, token)
    [job] = (await lease(client, token))["jobs"]
    [export] = job["items"]
    assert export["op"] == "masters.export"
    assert export["export"]["kinds"] == ["ledger", "group", "voucher_type", "stock_item"]
    cust_name = "Rhein Chemie Synthetic Existing GmbH"
    masters = {
        "ledger": [
            {"name": "Export Sales", "parent": "Sales Accounts"},
            {"name": cust_name, "parent": "Sundry Debtors"},
        ],
        "group": [{"name": "Sundry Debtors", "parent": "Current Assets"}],
        "voucher_type": [{"name": "Sales", "parent": "Sales"}],
        "stock_item": [{"name": "Acetone", "parent": None}],
    }
    await report(
        client,
        token,
        job["id"],
        [{"id": export["id"], "outcome": "exported", "masters": masters}],
    )
    current, _ = await mappings(client, ws)
    assert [m["name"] for m in current["tally"]["ledgers"]] == ["Export Sales", cust_name]
    assert current["tally"]["voucher_types"] == [{"name": "Sales", "parent": "Sales", "guid": None}]
    assert current["tally"]["stock_items_count"] == 1
    assert current["masters_synced_at"] is not None
    # A customer whose ledger already exists in Tally is linked, not created.
    r = await client.post(
        "/api/v1/parties",
        json={"legal_name": cust_name, "roles": ["customer"], "country": "DE"},
        headers=ws.headers(),
    )
    assert r.status_code == 201
    await reconcile(ws)
    assert (await lease(client, token))["jobs"] == []
    [ledger] = await sync_log(client, ws, kind="ledger")
    assert (ledger["status"], ledger["error_code"]) == ("succeeded", "matched_existing_ledger")
    linked = await scalar(
        ws, "SELECT created_by_sync FROM tally_party_ledgers WHERE party_id = :p", p=r.json()["id"]
    )
    assert linked is False


async def test_a_changed_customer_alters_its_ledger_and_supersedes_unsent_versions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _ledger_job(client, ws)
    [item] = job["items"]
    await report(client, token, job["id"], [created(item["id"])])
    party_id = await scalar(
        ws, "SELECT source_id FROM tally_sync_items WHERE id = :id", id=item["id"]
    )
    party = (await client.get(f"/api/v1/parties/{party_id}", headers=ws.headers())).json()
    for n in (1, 2):
        # The mailing name on the ledger follows the legal name; the ledger keeps its name.
        r = await client.patch(
            f"/api/v1/parties/{party_id}",
            json={"legal_name": f"Rhein Chemie Synthetic GmbH & Co KG {n}"},
            headers={**ws.headers(), "If-Match": f'W/"{party["version"]}"'},
        )
        assert r.status_code == 200, r.text
        party = r.json()
        await reconcile(ws)
    ledgers = await sync_log(client, ws, kind="ledger")
    statuses = sorted(i["status"] for i in ledgers)
    assert statuses == ["pending", "succeeded", "superseded"]
    [job] = (await lease(client, token))["jobs"]
    [alter] = job["items"]
    assert alter["ledger"]["action"] == "alter"
    assert alter["ledger"]["name"] == item["ledger"]["name"]
    assert alter["ledger"]["mailing_name"] == "Rhein Chemie Synthetic GmbH & Co KG 2"


async def test_a_key_never_leases_or_reports_another_workspaces_work(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    token_a, job_a = await _ledger_job(client, ws)
    token_b = await ready(client, other_ws)
    # Work queued in A is invisible to B's bridge...
    await execute(
        ws,
        "UPDATE tally_jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
        id=job_a["id"],
    )
    assert (await lease(client, token_b))["jobs"] == []
    # ...B can't report A's job, nor see A's sync log...
    r = await client.post(
        f"{BRIDGE}/jobs/{job_a['id']}/result",
        json={"items": [created(job_a["items"][0]["id"])]},
        headers=bridge(token_b),
    )
    assert r.status_code == 404
    assert [i["kind"] for i in await sync_log(client, other_ws)] == ["export_masters"]
    item = job_a["items"][0]["id"]
    assert (await client.get(f"{SYNC_LOG}/{item}", headers=other_ws.headers())).status_code == 404
    assert (
        await client.post(f"{SYNC_LOG}/{item}/retry", headers=other_ws.headers())
    ).status_code == 404
    # ...and A's work is still A's.
    [again] = (await lease(client, token_a))["jobs"]
    assert [i["id"] for i in again["items"]] == [item]


async def test_sync_log_pages_and_filters(client: httpx.AsyncClient, ws: Workspace) -> None:
    await ready(client, ws)
    for _ in range(3):
        await customer(client, ws)
    await reconcile(ws)
    r = await client.get(SYNC_LOG, params={"limit": 2, "kind": "ledger"}, headers=ws.headers())
    page = r.json()
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = (
        await client.get(
            SYNC_LOG,
            params={"limit": 2, "kind": "ledger", "cursor": page["next_cursor"]},
            headers=ws.headers(),
        )
    ).json()
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None
    ids = [i["id"] for i in page["items"] + rest["items"]]
    assert len(set(ids)) == 3
    assert (
        await client.get(SYNC_LOG, params={"status": "bogus"}, headers=ws.headers())
    ).status_code == 422
    assert (
        await client.get(SYNC_LOG, params={"cursor": "junk"}, headers=ws.headers())
    ).status_code == 400
    one = (await client.get(f"{SYNC_LOG}/{ids[0]}", headers=ws.headers())).json()
    assert one["kind_label"] == "Customer ledger"
    assert one["status_label"] == "Waiting"


async def test_status_before_anything_is_set_up(client: httpx.AsyncClient, ws: Workspace) -> None:
    status = (await client.get(TALLY, headers=ws.headers())).json()
    assert status["enabled"] is False
    assert status["connection"] == "not_set_up"
    assert status["counts"]["pending"] == 0
    await new_key(client, ws)
    status = (await client.get(TALLY, headers=ws.headers())).json()
    assert status["connection"] == "waiting_for_bridge"


async def test_a_bridge_not_seen_for_a_while_is_offline(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = (await new_key(client, ws))["token"]
    await register(client, token)
    await execute(ws, "UPDATE tally_bridges SET last_seen_at = now() - interval '1 hour'")
    status = (await client.get(TALLY, headers=ws.headers())).json()
    assert status["connection"] == "offline"
    assert status["last_seen_at"] < clock.now().isoformat()


async def test_names_are_read_from_tally_before_sync_is_turned_on(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = str((await new_key(client, ws))["token"])
    await register(client, token)  # no mapping saved yet
    [job] = (await lease(client, token))["jobs"]
    assert job["company"] is None
    [export] = job["items"]
    assert export["op"] == "masters.export"
    masters = {
        "ledger": [{"name": "Export Sales", "parent": "Sales Accounts"}],
        "group": [],
        "voucher_type": [{"name": "Sales", "parent": "Sales"}],
        "stock_item": [],
    }
    await report(
        client, token, job["id"], [{"id": export["id"], "outcome": "exported", "masters": masters}]
    )
    current, etag = await mappings(client, ws)
    assert etag == 'W/"0"'
    assert current["enabled"] is False
    assert [m["name"] for m in current["tally"]["ledgers"]] == ["Export Sales"]
    # The first save still starts from version 0; vouchers wait until sync is on.
    saved = await set_mapping(client, ws, enabled=False)
    assert saved["version"] == 1
    await customer(client, ws)
    await reconcile(ws)
    assert (await lease(client, token))["jobs"] == []


async def test_a_change_tally_does_not_show_sends_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _ledger_job(client, ws)
    [item] = job["items"]
    await report(client, token, job["id"], [created(item["id"])])
    party_id = await scalar(
        ws, "SELECT source_id FROM tally_sync_items WHERE id = :id", id=item["id"]
    )
    party = (await client.get(f"/api/v1/parties/{party_id}", headers=ws.headers())).json()
    r = await client.patch(
        f"/api/v1/parties/{party_id}",
        json={"notes": "Prefers calls before noon"},
        headers={**ws.headers(), "If-Match": f'W/"{party["version"]}"'},
    )
    assert r.status_code == 200, r.text
    await reconcile(ws)
    assert (await lease(client, token))["jobs"] == []
    ledgers = await sync_log(client, ws, kind="ledger")
    assert {(i["status"], i["error_code"]) for i in ledgers} == {
        ("succeeded", None),
        ("succeeded", "ledger_unchanged"),
    }
