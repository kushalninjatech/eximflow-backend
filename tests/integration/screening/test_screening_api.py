"""Screening end to end over the API, AI off (GLOBAL_PLAN §6 G1 `screening`, ADR 0235).

Acceptance: a party near-matching a synthetic listed entity blocks order confirmation (409
`screening_unresolved`) until an owner clears it with a reason; a list update re-screens every live
party; each result names list and version. Every name is an invented look-alike.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import httpx
import pytest

from app.clients.screening_lists.base import ListName
from app.core.constants import Role
from app.core.screening_constants import ListNameKind
from app.services.screening.ingestion import ScreeningListIngestion
from tests.integration.conftest import Workspace
from tests.integration.payments.support import sales_order
from tests.integration.screening.conftest import (
    API,
    LISTED_COMPANY,
    LISTED_PERSON,
    fire_timers,
    for_ws,
    load,
    new_party,
    ok,
    tag,
)

pytestmark = pytest.mark.integration


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def ai_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=ws.headers())
    ok(r)


async def screenings(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> list[Any]:
    page = ok(await client.get(f"{API}/parties/{party_id}/screenings", headers=ws.headers()))
    return page["items"]  # type: ignore[no-any-return]


async def latest_detail(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> Any:
    latest = (await screenings(client, ws, party_id))[0]
    assert latest["is_latest"]
    return ok(await client.get(f"{API}/screenings/{latest['id']}", headers=ws.headers()))


async def decide(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    match: dict[str, Any],
    decision: str = "cleared",
    reason: str = "Different company: other registration number and address.",
) -> httpx.Response:
    return await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={"decision": decision, "reason": reason},
        headers=if_match(headers, match["version"]),
    )


async def confirm(client: httpx.AsyncClient, ws: Workspace, so_id: str) -> httpx.Response:
    return await client.post(
        f"{API}/orders/sales-orders/{so_id}/transitions",
        json={"to": "confirmed"},
        headers=ws.headers(),
    )


# ---------------------------------------------------------------- acceptance


async def test_near_match_holds_confirmation_until_an_owner_clears_it(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    await ai_off(client, ws)
    await load(ingestion, version="synthetic-1")
    party = await new_party(client, ws, "Zorvanthe Petro-Trade Ltd")

    # Screened when created: one possible match, naming the list and its version.
    [screening] = await screenings(client, ws, party["id"])
    assert screening["trigger"] == "party_created"
    assert screening["status"] == "potential_match"
    assert screening["pending_count"] == 1
    assert [(x["list_code"], x["version_label"]) for x in screening["lists"]] == [
        ("fake", "synthetic-1")
    ]
    detail = ok(await client.get(f"{API}/screenings/{screening['id']}", headers=ws.headers()))
    [match] = detail["matches"]
    assert match["list_code"] == "fake"
    assert match["list_name"] == "Synthetic test list"
    assert match["version_label"] == "synthetic-1"
    assert match["entry_ref"] == "SYN-C-1"
    assert match["listed_name"] == "Zorvanthe Petrotrade LLC"
    assert match["match_type"] == "exact"
    assert match["status"] == "pending"

    so = await sales_order(client, ws, party["id"], status="pi_issued")
    held = await confirm(client, ws, so["id"])
    assert held.status_code == 409, held.text
    problem = held.json()
    assert problem["details"]["code"] == "screening_unresolved"
    [blocked] = problem["details"]["parties"]
    assert blocked["party_id"] == party["id"]
    assert blocked["match_ids"] == [match["id"]]
    assert "Zorvanthe Petro-Trade Ltd" in problem["detail"]

    # Nobody but an owner or finance decides; a decision needs If-Match and a real reason.
    for role in (Role.SALES, Role.ADMIN, Role.VIEWER):
        denied = await decide(client, await ws.add_member(role), match)
        assert denied.status_code == 403, role
    no_version = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={"decision": "cleared", "reason": "Different company entirely."},
        headers=ws.headers(),
    )
    assert no_version.status_code == 428
    stale = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={"decision": "cleared", "reason": "Different company entirely."},
        headers=if_match(ws.headers(), 9),
    )
    assert stale.status_code == 412
    short = await decide(client, ws.headers(), match, reason="ok")
    assert short.status_code == 422

    cleared = await decide(client, ws.headers(), match)
    assert cleared.status_code == 200, cleared.text
    assert cleared.headers["ETag"] == 'W/"2"'
    body = cleared.json()
    assert body["status"] == "cleared"
    assert body["decided_by"] is not None
    assert body["decision_reason"].startswith("Different company")

    confirmed = ok(await confirm(client, ws, so["id"]))
    assert confirmed["status"] == "confirmed"

    # The decision is in the party's history and the log shows nothing unresolved.
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": party["id"]},
            headers=ws.headers(),
        )
    )
    summaries = [e["summary"] for e in history["items"]]
    assert any(s.startswith("Cleared Synthetic test list entry SYN-C-1") for s in summaries)
    assert any(s.startswith("Screened Zorvanthe Petro-Trade Ltd") for s in summaries)
    unresolved = ok(
        await client.get(f"{API}/screenings", params={"unresolved": True}, headers=ws.headers())
    )
    assert unresolved["items"] == []


async def test_a_confirmed_match_keeps_the_hold_until_an_owner_authorises_the_trade(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    """ADR 0234 §6: confirmed holds; only an owner authorises, with a reference."""
    await load(ingestion)
    party = await new_party(client, ws, "Иванор Петраск Сергеев")
    detail = await latest_detail(client, ws, party["id"])
    [match] = detail["matches"]
    assert match["entry_ref"] == "SYN-P-1"
    so = await sales_order(client, ws, party["id"], status="pi_issued")

    finance = await ws.add_member(Role.FINANCE)
    r = await decide(
        client, finance, match, "confirmed", "Same person: passport and birth date agree."
    )
    confirmed = ok(r)
    assert confirmed["status"] == "confirmed"
    assert confirmed["authorisation_reference"] is None

    # Confirmed is not a release: the order stays held, and the problem says why.
    held = await confirm(client, ws, so["id"])
    assert held.status_code == 409
    problem = held.json()
    assert problem["details"]["code"] == "screening_unresolved"
    assert "confirmed" in problem["detail"]
    [blocked] = problem["details"]["parties"]
    assert blocked["confirmed_match_ids"] == [match["id"]]
    assert blocked["pending_match_ids"] == []
    assert blocked["screening_id"] == match["screening_id"]
    unresolved = ok(
        await client.get(f"{API}/screenings", params={"unresolved": True}, headers=ws.headers())
    )
    assert [s["confirmed_count"] for s in unresolved["items"]] == [1]

    # Finance (and admins) can't authorise; an owner can't without the licence or legal basis.
    authorise = {
        "decision": "authorised",
        "reason": "Goods outside the measures' scope; legal opinion on file.",
        "authorisation_reference": "GL-SYN-0042",
    }
    for headers in (finance, await ws.add_member(Role.ADMIN)):
        r = await client.post(
            f"{API}/screening-matches/{match['id']}/decide",
            json=authorise,
            headers=if_match(headers, confirmed["version"]),
        )
        assert r.status_code == 403, r.text
    r = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={**authorise, "authorisation_reference": None},
        headers=if_match(ws.headers(), confirmed["version"]),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "authorisation_reference_required"
    r = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={**authorise, "authorisation_reference": "   "},
        headers=if_match(ws.headers(), confirmed["version"]),
    )
    assert r.status_code == 422
    assert (await confirm(client, ws, so["id"])).status_code == 409

    r = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json=authorise,
        headers=if_match(ws.headers(), confirmed["version"]),
    )
    authorised = ok(r)
    assert authorised["status"] == "authorised"
    assert authorised["authorisation_reference"] == "GL-SYN-0042"
    assert ok(await confirm(client, ws, so["id"]))["status"] == "confirmed"

    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": party["id"]},
            headers=ws.headers(),
        )
    )
    summaries = [e["summary"] for e in history["items"]]
    assert any(s.startswith("Confirmed Synthetic test list entry SYN-P-1") for s in summaries)
    assert any(s.startswith("Authorised trade with") and "GL-SYN-0042" in s for s in summaries)


async def test_a_clear_party_confirms_and_a_workspace_without_lists_is_never_held(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    unscreened = await new_party(client, ws, "Zorvanthe Petrotrade")
    assert await screenings(client, ws, unscreened["id"]) == []  # no list loaded yet
    so = await sales_order(client, ws, unscreened["id"], status="pi_issued")
    assert (await confirm(client, ws, so["id"])).status_code == 200

    await load(ingestion)
    clean = await new_party(client, ws, f"Meridian Synthetic Exports {tag()}")
    [screening] = await screenings(client, ws, clean["id"])
    assert screening["status"] == "clear"
    so = await sales_order(client, ws, clean["id"], status="pi_issued")
    assert (await confirm(client, ws, so["id"])).status_code == 200


async def test_the_hold_screens_a_party_that_was_never_screened(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    """Created before any list was loaded, and no re-screen ran yet: confirming screens first,
    and that screening is kept although the confirmation is refused (ADR 0235 §3)."""
    party = await new_party(client, ws, "Zorvan Petro Trading Co")
    so = await sales_order(client, ws, party["id"], status="pi_issued")
    await load(ingestion)
    held = await confirm(client, ws, so["id"])
    assert held.status_code == 409
    details = held.json()["details"]
    assert details["code"] == "screening_unresolved"
    [blocked] = details["parties"]
    assert blocked["party_id"] == party["id"]
    assert len(blocked["pending_match_ids"]) == 1

    detail = ok(
        await client.get(f"{API}/screenings/{blocked['screening_id']}", headers=ws.headers())
    )
    assert detail["trigger"] == "order_confirmation"
    assert detail["context_type"] == "sales_order"
    assert detail["context_id"] == so["id"]
    [match] = detail["matches"]
    assert match["id"] == blocked["pending_match_ids"][0]
    assert match["status"] == "pending"

    ok(await decide(client, ws.headers(), match))
    assert ok(await confirm(client, ws, so["id"]))["status"] == "confirmed"
    # The kept screening is the party's only one: the refused request didn't roll it back.
    assert len(await screenings(client, ws, party["id"])) == 1


async def test_renaming_a_party_screens_it_again(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    await load(ingestion)
    party = await new_party(client, ws, f"Kestrel Volnaya Foods {tag()}")
    assert (await screenings(client, ws, party["id"]))[0]["status"] == "clear"
    # Notes don't change what is screened.
    r = await client.patch(
        f"{API}/parties/{party['id']}",
        json={"notes": "Synthetic note"},
        headers=if_match(ws.headers(), party["version"]),
    )
    party = ok(r)
    assert len(await screenings(client, ws, party["id"])) == 1
    r = await client.patch(
        f"{API}/parties/{party['id']}",
        json={"legal_name": "Zorvanthe Petrotrade Limited"},
        headers=if_match(ws.headers(), party["version"]),
    )
    ok(r)
    log = await screenings(client, ws, party["id"])
    assert [s["trigger"] for s in log] == ["party_changed", "party_created"]
    assert [s["is_latest"] for s in log] == [True, False]
    assert log[0]["status"] == "potential_match"


# ---------------------------------------------------------------- list updates


async def test_a_list_update_rescreens_every_live_party(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    near = await new_party(client, ws, "Zorvanthe Petrotrade S.A.")
    clean = await new_party(client, ws, f"Orvanto Synthetic Foods {tag()}")
    archived = await new_party(client, ws, "Zorvanthe Petrotrade GmbH")
    r = await client.delete(
        f"{API}/parties/{archived['id']}", headers=if_match(ws.headers(), archived["version"])
    )
    assert r.status_code == 204, r.text
    ingestion = for_ws(ws)

    v1 = await load(ingestion, version="synthetic-1")
    assert await ingestion.schedule_rescreens(v1.version_id) == 1  # type: ignore[arg-type]
    assert await fire_timers(ws) >= 1
    near_log = await screenings(client, ws, near["id"])
    assert [(s["trigger"], s["status"]) for s in near_log] == [("list_update", "potential_match")]
    assert near_log[0]["lists"][0]["version_label"] == "synthetic-1"
    assert [s["status"] for s in await screenings(client, ws, clean["id"])] == ["clear"]
    assert await screenings(client, ws, archived["id"]) == []  # archived: not re-screened

    # A decision carries over while the listed entry and the party's names stay the same.
    [match] = (await latest_detail(client, ws, near["id"]))["matches"]
    ok(await decide(client, ws.headers(), match))
    changed_person = replace(
        LISTED_PERSON,
        names=(*LISTED_PERSON.names, ListName("Ivo Sergeyev", ListNameKind.ALIAS)),
    )
    v2 = await load(ingestion, [LISTED_COMPANY, changed_person], version="synthetic-2")
    await ingestion.schedule_rescreens(v2.version_id)  # type: ignore[arg-type]
    await fire_timers(ws)
    detail = await latest_detail(client, ws, near["id"])
    assert detail["lists"][0]["version_label"] == "synthetic-2"
    [carried] = detail["matches"]
    assert carried["status"] == "cleared"
    assert carried["carried_from_id"] == match["id"]
    assert carried["version_label"] == "synthetic-2"
    assert detail["pending_count"] == 0
    assert len(await screenings(client, ws, clean["id"])) == 2

    # The listed entry changed: the match comes back for review.
    changed_company = replace(
        LISTED_COMPANY,
        names=(*LISTED_COMPANY.names, ListName("Zorvanthe Holding", ListNameKind.ALIAS)),
    )
    v3 = await load(ingestion, [changed_company, changed_person], version="synthetic-3")
    await ingestion.schedule_rescreens(v3.version_id)  # type: ignore[arg-type]
    await fire_timers(ws)
    detail = await latest_detail(client, ws, near["id"])
    [again] = detail["matches"]
    assert again["status"] == "pending"
    assert again["carried_from_id"] is None
    log = await screenings(client, ws, near["id"])
    assert [s["is_latest"] for s in log] == [True, False, False]
    unresolved = ok(
        await client.get(f"{API}/screenings", params={"unresolved": True}, headers=ws.headers())
    )
    assert [s["party_id"] for s in unresolved["items"]] == [near["id"]]


async def test_rescreening_runs_in_batches(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "screening_rescreen_batch", 2)
    parties = [await new_party(client, ws, f"Synthetic Batch Party {i} {tag()}") for i in range(5)]
    ingestion = for_ws(ws)
    v1 = await load(ingestion)
    await ingestion.schedule_rescreens(v1.version_id)  # type: ignore[arg-type]
    # 2 + 2 + 1: each full batch schedules the next run at once.
    fired = 0
    for _ in range(5):
        fired += await fire_timers(ws)
    assert fired == 3
    for party in parties:
        assert len(await screenings(client, ws, party["id"])) == 1


# ---------------------------------------------------------------- by hand, reads, errors


async def test_screen_by_hand(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    party = await new_party(client, ws, "Zorvan Petro Trading")
    no_lists = await client.post(f"{API}/parties/{party['id']}/screenings", headers=ws.headers())
    assert no_lists.status_code == 409
    assert no_lists.json()["details"]["code"] == "no_lists"

    await load(ingestion)
    viewer = await ws.add_member(Role.VIEWER)
    denied = await client.post(f"{API}/parties/{party['id']}/screenings", headers=viewer)
    assert denied.status_code == 403
    sales = await ws.add_member(Role.SALES)
    detail = ok(await client.post(f"{API}/parties/{party['id']}/screenings", headers=sales), 201)
    assert detail["trigger"] == "manual"
    assert detail["screened_by"] is not None
    assert [m["matched_name"] for m in detail["matches"]] == ["Zorvan Petro Trading"]
    # Readers see the log and the lists.
    log = ok(await client.get(f"{API}/screenings", headers=viewer))
    assert detail["id"] in [s["id"] for s in log["items"]]
    lists = ok(await client.get(f"{API}/screening-lists", headers=viewer))
    fake = next(x for x in lists["lists"] if x["list_code"] == "fake")
    assert fake["current"]["version_label"] == "synthetic-1"
    assert fake["current"]["entry_count"] == 2
    uk = next(x for x in lists["lists"] if x["list_code"] == "uk_sl")
    assert uk["licence"].startswith("Open Government Licence")
    assert uk["current"] is None
    assert lists["notice"]


async def test_archived_and_missing_parties(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    await load(ingestion)
    party = await new_party(client, ws, f"Velantra Synthetic {tag()}")
    r = await client.delete(
        f"{API}/parties/{party['id']}", headers=if_match(ws.headers(), party["version"])
    )
    assert r.status_code == 204
    archived = await client.post(f"{API}/parties/{party['id']}/screenings", headers=ws.headers())
    assert archived.status_code == 409
    assert archived.json()["details"]["code"] == "subject_archived"
    missing = "01900000-0000-7000-8000-000000000000"
    assert (
        await client.get(f"{API}/parties/{missing}/screenings", headers=ws.headers())
    ).status_code == 404
    assert (
        await client.get(f"{API}/screenings/{missing}", headers=ws.headers())
    ).status_code == 404
    r = await client.post(
        f"{API}/screening-matches/{missing}/decide",
        json={"decision": "cleared", "reason": "Different company entirely."},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 404


async def test_a_superseded_match_cannot_be_decided(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    await load(ingestion)
    party = await new_party(client, ws, "Zorvanthe Petrotrade")
    [old] = (await latest_detail(client, ws, party["id"]))["matches"]
    ok(await client.post(f"{API}/parties/{party['id']}/screenings", headers=ws.headers()), 201)
    r = await decide(client, ws.headers(), old)
    assert r.status_code in (409, 412)
    detail = ok(await client.get(f"{API}/screenings/{old['screening_id']}", headers=ws.headers()))
    assert detail["matches"][0]["status"] == "superseded"
    r = await decide(client, ws.headers(), detail["matches"][0])
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "match_superseded"


async def test_screening_log_pages_and_filters(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    await load(ingestion)
    for i in range(3):
        await new_party(client, ws, f"Synthetic Page Party {i} {tag()}")
    await new_party(client, ws, "Zorvanthe Petrotrade Kolvex")
    first = ok(await client.get(f"{API}/screenings", params={"limit": 2}, headers=ws.headers()))
    assert len(first["items"]) == 2
    rest = ok(
        await client.get(
            f"{API}/screenings",
            params={"limit": 2, "cursor": first["next_cursor"]},
            headers=ws.headers(),
        )
    )
    ids = [s["id"] for s in first["items"] + rest["items"]]
    assert len(ids) == len(set(ids)) == 4
    hits = ok(
        await client.get(
            f"{API}/screenings", params={"status": "potential_match"}, headers=ws.headers()
        )
    )
    assert [s["screened_names"] for s in hits["items"]] == [["Zorvanthe Petrotrade Kolvex"]]
    bad = await client.get(f"{API}/screenings", params={"status": "maybe"}, headers=ws.headers())
    assert bad.status_code == 422
