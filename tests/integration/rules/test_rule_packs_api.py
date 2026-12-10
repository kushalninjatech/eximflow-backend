"""Rule packs, required-documents preview and rule suggestions through the API."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.rules.helpers import FACTS, custom_pack, if_match, rule

URL = "/api/v1/rule-packs"
PREVIEW = "/api/v1/required-documents/preview"
SUGGESTIONS = "/api/v1/rule-suggestions"


async def preview(client: httpx.AsyncClient, ws: Workspace, **facts: Any) -> dict[str, Any]:
    r = await client.post(PREVIEW, json={"facts": {**FACTS, **facts}}, headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.json()


def codes(body: dict[str, Any]) -> set[str]:
    return {d["document_type_code"] for d in body["documents"]}


async def create(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    r = await client.post(URL, json=custom_pack(**kw), headers=ws.headers())
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- preview


async def test_preview_uses_starter_packs_until_the_workspace_has_its_own(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = await preview(client, ws)
    assert body["source"] == "starter"
    assert {p["code"] for p in body["packs"]} == {
        "_global",
        "AU",
        "BR",
        "CA",
        "CN",
        "EG",
        "EU",
        "GB",
        "GCC",
        "IN",
        "KE",
        "KR",
        "NG",
        "US",
    }
    assert {"CI", "PL", "COO", "PHYTO", "COA", "HEALTH", "DRAFT"} <= codes(body)
    phyto = next(d for d in body["documents"] if d["document_type_code"] == "PHYTO")
    assert phyto["level"] == "mandatory"
    assert phyto["reasons"][0]["pack_code"] == "GCC"
    assert any("destination AE is in GCC" in m for m in phyto["reasons"][0]["matched"])


async def test_changing_destination_or_payment_terms_recomputes_deterministically(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    gcc = await preview(client, ws)
    again = await preview(client, ws)
    assert gcc == again
    eu = await preview(client, ws, destination_country="DE")
    assert codes(eu) - codes(gcc) == {"ENS"}
    assert {"COO", "COA", "HEALTH"} <= codes(gcc) - codes(eu)
    open_account = await preview(client, ws, payment_method="open_account")
    assert codes(gcc) - codes(open_account) == {"DRAFT"}
    cif = await preview(client, ws, incoterm="CIF")
    assert codes(cif) - codes(gcc) == {"INS"}


async def test_preview_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    for bad in ({"origin_country": "India"}, {"hs_codes": ["9"]}, {"payment_method": "barter"}):
        r = await client.post(PREVIEW, json={"facts": {**FACTS, **bad}}, headers=ws.headers())
        assert r.status_code == 422, bad


async def test_viewer_can_preview_but_not_manage(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(PREVIEW, json={"facts": FACTS}, headers=viewer)).status_code == 200
    assert (await client.get(URL, headers=viewer)).status_code == 200
    assert (await client.post(URL, json=custom_pack(), headers=viewer)).status_code == 403
    ops = await ws.add_member(Role.OPS)
    assert (await client.post(f"{URL}/install-starter", headers=ops)).status_code == 403
    assert (await client.post(PREVIEW, json={"facts": FACTS})).status_code == 401


# ---------------------------------------------------------------- install starter


async def test_install_starter_is_idempotent_and_switches_preview_to_tenant(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    first = (await client.post(f"{URL}/install-starter", headers=h)).json()
    assert {p["code"] for p in first} == {
        "_global",
        "AU",
        "BR",
        "CA",
        "CN",
        "EG",
        "EU",
        "GB",
        "GCC",
        "IN",
        "KE",
        "KR",
        "NG",
        "US",
    }
    assert all(p["origin"] == "starter" and p["published_version_no"] == 1 for p in first)
    assert all(p["published"]["status"] == "published" for p in first)
    assert (await client.post(f"{URL}/install-starter", headers=h)).json() == []
    listed = (await client.get(URL, headers=h)).json()["items"]
    assert [p["code"] for p in listed] == [
        "AU",
        "BR",
        "CA",
        "CN",
        "EG",
        "EU",
        "GB",
        "GCC",
        "IN",
        "KE",
        "KR",
        "NG",
        "US",
        "_global",
    ]
    tenant = await preview(client, ws)
    assert tenant["source"] == "tenant"
    starter = await preview(client, ws)
    assert tenant["documents"] == starter["documents"]


# ---------------------------------------------------------------- lifecycle


async def test_create_edit_publish_lifecycle(client: httpx.AsyncClient, ws: Workspace) -> None:
    await client.post(f"{URL}/install-starter", headers=ws.headers())
    pack = await create(client, ws)
    assert pack["published_version_no"] is None
    assert pack["draft"]["version_no"] == 1
    assert pack["draft"]["rules"][0]["rule_key"] == "tenant.sortex"
    # A draft doesn't change required documents.
    assert "SORTEX" not in codes(await preview(client, ws))

    r = await client.post(f"{URL}/{pack['id']}/publish", headers=if_match(ws, pack["version"]))
    assert r.status_code == 200, r.text
    published = r.json()
    assert published["published_version_no"] == 1
    assert published["draft"] is None
    assert r.headers["etag"] == f'W/"{published["version"]}"'
    found = await preview(client, ws)
    sortex = next(d for d in found["documents"] if d["document_type_code"] == "SORTEX")
    assert sortex["provider"] == "supplier"
    assert sortex["reasons"][0]["pack_code"] == "TENANT-SORTEX"
    assert "SORTEX" not in codes(await preview(client, ws, destination_country="SA"))

    # Editing starts draft v2; v1 stays what the engine uses until v2 is published.
    update = {
        "name": "Sortex on cumin, all GCC",
        "jurisdiction": "GCC",
        "rules": [
            rule(
                "tenant.sortex", "SORTEX", side="destination", conditions={"hs_prefixes": ["0909"]}
            )
        ],
        "notes": "Widen to GCC",
    }
    r = await client.put(
        f"{URL}/{pack['id']}", json=update, headers=if_match(ws, published["version"])
    )
    assert r.status_code == 200, r.text
    edited = r.json()
    assert (edited["draft"]["version_no"], edited["published_version_no"]) == (2, 1)
    assert "SORTEX" not in codes(await preview(client, ws, destination_country="SA"))
    r = await client.post(
        f"{URL}/{pack['id']}/publish", json={"notes": "go"}, headers=if_match(ws, edited["version"])
    )
    assert r.status_code == 200
    assert "SORTEX" in codes(await preview(client, ws, destination_country="SA"))

    versions = (await client.get(f"{URL}/{pack['id']}/versions", headers=ws.headers())).json()
    assert [(v["version_no"], v["status"]) for v in versions] == [
        (1, "published"),
        (2, "published"),
    ]
    v1 = (await client.get(f"{URL}/{pack['id']}/versions/1", headers=ws.headers())).json()
    assert v1["rules"][0]["conditions"]["destination_countries"] == ["AE"]
    assert (
        await client.get(f"{URL}/{pack['id']}/versions/9", headers=ws.headers())
    ).status_code == 404


async def test_publish_without_a_draft_is_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    pack = await create(client, ws)
    r = await client.post(f"{URL}/{pack['id']}/publish", headers=if_match(ws, 1))
    r = await client.post(f"{URL}/{pack['id']}/publish", headers=if_match(ws, r.json()["version"]))
    assert r.status_code == 409


async def test_concurrency_headers(client: httpx.AsyncClient, ws: Workspace) -> None:
    pack = await create(client, ws)
    body = {k: pack[k] for k in ("name", "jurisdiction")} | {"rules": []}
    assert (
        await client.put(f"{URL}/{pack['id']}", json=body, headers=ws.headers())
    ).status_code == 428
    r = await client.put(f"{URL}/{pack['id']}", json=body, headers=if_match(ws, 99))
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 1}
    assert (
        await client.post(f"{URL}/{pack['id']}/publish", headers=ws.headers())
    ).status_code == 428


@pytest.mark.parametrize(
    "overrides",
    [
        {"rules": [rule("dup.key", "CI"), rule("dup.key", "PL")]},
        {
            "dependencies": [
                {"document_type_code": "AA", "depends_on_type_code": "BB"},
                {"document_type_code": "BB", "depends_on_type_code": "AA"},
            ]
        },
    ],
)
async def test_unpublishable_content_is_422(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    r = await client.post(URL, json=custom_pack(**overrides), headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"]["problems"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"jurisdiction": "Europe"},
        {"code": "has space"},
        {"rules": [rule("Bad Key", "CI")]},
        {"rules": [rule("ok.key", "ci-x")]},
        {"rules": [rule("ok.key", "CI", conditions={"destination_regions": ["MARS"]})]},
        {"rules": [rule("ok.key", "CI", provider="cousin")]},
        {"dependencies": [{"document_type_code": "CI", "depends_on_type_code": "CI"}]},
    ],
)
async def test_validation(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    assert (
        await client.post(URL, json=custom_pack(**overrides), headers=ws.headers())
    ).status_code == 422


async def test_duplicate_code_and_idempotent_create(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = {**ws.headers(), "Idempotency-Key": "pack-create-1"}
    first = await client.post(URL, json=custom_pack(), headers=h)
    replay = await client.post(URL, json=custom_pack(), headers=h)
    assert first.status_code == replay.status_code == 201
    assert first.json()["id"] == replay.json()["id"]
    assert (await client.post(URL, json=custom_pack(), headers=ws.headers())).status_code == 409


async def test_archive_frees_the_code_and_hides_the_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pack = await create(client, ws)
    r = await client.delete(f"{URL}/{pack['id']}", headers=if_match(ws, pack["version"]))
    assert r.status_code == 204
    assert (await client.get(f"{URL}/{pack['id']}", headers=ws.headers())).status_code == 404
    await create(client, ws)


async def test_filters(client: httpx.AsyncClient, ws: Workspace) -> None:
    await client.post(f"{URL}/install-starter", headers=ws.headers())
    r = await client.get(URL, params={"jurisdiction": "GCC", "limit": 1}, headers=ws.headers())
    assert [p["code"] for p in r.json()["items"]] == ["GCC"]
    page = await client.get(URL, params={"limit": 2}, headers=ws.headers())
    nxt = await client.get(
        URL, params={"limit": 2, "cursor": page.json()["next_cursor"]}, headers=ws.headers()
    )
    assert [p["code"] for p in nxt.json()["items"]] == ["CA", "CN"]


# ---------------------------------------------------------------- suggestions


def suggestion(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "title": "Al Noor asked for a sortex report on 3 of the last 4 cumin orders",
        "proposed_rule": rule(
            "tenant.al_noor.sortex",
            "SORTEX",
            provider="supplier",
            conditions={"destination_countries": ["AE"], "hs_prefixes": ["0909"]},
        ),
        "evidence": [
            {"kind": "correction", "ref": "msg-syn-101", "summary": "Buyer asked for sortex"},
            {"kind": "correction", "ref": "msg-syn-133", "summary": "Again on the next order"},
        ],
        "source": "feedback",
        "confidence": "0.82",
    }
    body.update(kw)
    return body


async def test_accepting_a_suggestion_adds_it_to_a_draft_copied_from_published(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    gcc = next(
        p
        for p in (await client.post(f"{URL}/install-starter", headers=h)).json()
        if p["code"] == "GCC"
    )
    r = await client.post(SUGGESTIONS, json=suggestion(rule_pack_id=gcc["id"]), headers=h)
    assert r.status_code == 201, r.text
    s = r.json()
    assert (s["status"], s["confidence"]) == ("proposed", "0.8200")
    # Proposed rules are never used.
    assert "SORTEX" not in codes(await preview(client, ws))
    listed = (await client.get(SUGGESTIONS, params={"status": "proposed"}, headers=h)).json()
    assert [x["id"] for x in listed["items"]] == [s["id"]]

    r = await client.post(f"{SUGGESTIONS}/{s['id']}/accept", json={"note": "Yes"}, headers=h)
    assert r.status_code == 200, r.text
    accepted = r.json()
    assert accepted["status"] == "accepted"
    assert accepted["decided_by"] is not None
    pack = (await client.get(f"{URL}/{gcc['id']}", headers=h)).json()
    assert pack["draft"]["version_no"] == 2
    keys = [x["rule_key"] for x in pack["draft"]["rules"]]
    assert keys[-1] == "tenant.al_noor.sortex"
    assert len(keys) == len(pack["published"]["rules"]) + 1
    # Still a draft: a person publishes it.
    assert "SORTEX" not in codes(await preview(client, ws))
    await client.post(f"{URL}/{gcc['id']}/publish", headers=if_match(ws, pack["version"]))
    assert "SORTEX" in codes(await preview(client, ws))

    assert (
        await client.post(f"{SUGGESTIONS}/{s['id']}/accept", json={}, headers=h)
    ).status_code == 409
    again = await client.post(SUGGESTIONS, json=suggestion(rule_pack_id=gcc["id"]), headers=h)
    dup = await client.post(f"{SUGGESTIONS}/{again.json()['id']}/accept", json={}, headers=h)
    assert dup.status_code == 409


async def test_reject_and_missing_pack(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    s = (await client.post(SUGGESTIONS, json=suggestion(), headers=h)).json()
    assert (
        await client.post(f"{SUGGESTIONS}/{s['id']}/accept", json={}, headers=h)
    ).status_code == 400
    assert (
        await client.post(f"{SUGGESTIONS}/{s['id']}/reject", json={}, headers=h)
    ).status_code == 422
    r = await client.post(f"{SUGGESTIONS}/{s['id']}/reject", json={"reason": "One-off"}, headers=h)
    assert (r.status_code, r.json()["status"], r.json()["decision_note"]) == (
        200,
        "rejected",
        "One-off",
    )
    assert (await client.get(f"{SUGGESTIONS}/{s['id']}", headers=h)).json()["status"] == "rejected"
    assert (
        await client.get(f"{SUGGESTIONS}/00000000-0000-7000-8000-000000000000", headers=h)
    ).status_code == 404
    bad = suggestion(rule_pack_id="00000000-0000-7000-8000-000000000000")
    assert (await client.post(SUGGESTIONS, json=bad, headers=h)).status_code == 404
    assert (
        await client.post(SUGGESTIONS, json=suggestion(evidence=[]), headers=h)
    ).status_code == 422
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(SUGGESTIONS, json=suggestion(), headers=viewer)).status_code == 403
    assert (await client.get(SUGGESTIONS, headers=viewer)).status_code == 200
